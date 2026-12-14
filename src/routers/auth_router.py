"""Authentication routes using ``platform_core.auth.RedisMSALSessionManager`` & ``BrowserAuth``."""
from __future__ import annotations

import hmac
import logging
import secrets
from typing import Literal, Optional
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from platform_core.auth import AuthError, RedisMSALSessionManager, sanitize_return_to
from platform_core.middleware import set_theme_cookie as _set_theme_cookie
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from src.auth import (
    AuthenticatedUser,
    _infer_department,
    get_current_user,
    get_mock_personas,
    list_mock_personas,
    try_get_optional_user,
    validate_token,
)
from src.config import (
    get_allowed_origins,
    get_api_audience,
    get_client_id,
    get_client_secret,
    get_dd_app_url,
    get_environment,
    get_redirect_uri,
    get_tenant_id,
    is_mock_auth_enabled,
)
from src.db import get_runtime, get_user_theme_mode, set_user_theme_mode
from src.models import MockLoginRequest, MockPersona, UserProfile
from src.platform_auth import browser_auth
from src.services import demo_handoff, session_store
from src.services.dd_client import is_valid_table_segment

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_OIDC_BINDING_COOKIE = "dd_oidc_binding"
_HANDOFF_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class DemoHandoffCode(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class DemoSession(BaseModel):
    session: str = Field(pattern=r"^demo-session-[A-Za-z0-9_-]{43}$")


class DemoSessionTheme(BaseModel):
    session: str = Field(pattern=r"^demo-session-[A-Za-z0-9_-]{43}$")
    theme_mode: Literal["system", "light", "dark"]


def _msal_session_manager() -> Optional[RedisMSALSessionManager]:
    tenant_id = get_tenant_id()
    client_id = get_client_id()
    client_secret = get_client_secret()
    if not tenant_id or not client_id or not client_secret:
        return None
    return RedisMSALSessionManager(
        redis_client=get_runtime().redis,
        client_id=client_id,
        client_secret=client_secret,
        tenant_id=tenant_id,
        key_prefix="portal:oidc",
    )


def _issue_session_cookies(response: Response, token: str, max_age: int = 3600) -> None:
    """Set ``dd_portal_session`` (HttpOnly) and ``dd_csrf_token`` cookies bound to server session."""
    secure_cookie = get_environment() != "development"
    rec = session_store.get_session(token) if token.startswith(session_store.SESSION_PREFIX) else None
    csrf_token = (rec or {}).get("csrf_token") or secrets.token_urlsafe(32)
    response.set_cookie(
        key="dd_portal_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=secure_cookie,
        path="/",
        max_age=max_age,
    )
    response.set_cookie(
        key="dd_csrf_token",
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=secure_cookie,
        path="/",
        max_age=max_age,
    )


def _clear_session_cookies(response: Response) -> None:
    """Expire both ``dd_portal_session`` and ``dd_csrf_token`` cookies."""
    secure_cookie = get_environment() != "development"
    response.delete_cookie("dd_portal_session", path="/", samesite="lax", secure=secure_cookie)
    response.delete_cookie("dd_csrf_token", path="/", samesite="lax", secure=secure_cookie)


@router.get("/config")
async def auth_config(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
) -> dict:
    """Return runtime authentication configuration and current session authentication status."""
    oidc_enabled = bool(get_tenant_id() and get_client_id() and get_client_secret())
    user = await try_get_optional_user(request, authorization=authorization)
    old_session = request.cookies.get("dd_portal_session", "")
    if (
        user
        and (old_session.startswith("mock-") or old_session.startswith(session_store.SESSION_PREFIX))
        and user.raw_token
        and user.raw_token.startswith("mock-")
        and demo_handoff.get_handoff_secret()
    ):
        session_store.revoke_session(old_session)
        session = demo_handoff.create_session(user.raw_token.removeprefix("mock-").strip().lower())
        _issue_session_cookies(response, session, demo_handoff.SESSION_TTL)
    return {
        "environment": get_environment(),
        "mock_auth_enabled": is_mock_auth_enabled(),
        "oidc_enabled": oidc_enabled,
        "authenticated": user is not None,
    }


@router.get("/login")
async def login(request: Request, return_to: Optional[str] = Query(default=None)):
    """Initiate Entra ID OIDC Authorization Code + PKCE flow via ``RedisMSALSessionManager``."""
    b_auth = browser_auth()
    if b_auth is not None:
        return await run_in_threadpool(b_auth.login, return_to)

    manager = _msal_session_manager()
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Entra ID SSO is not configured.",
        )

    redirect_uri = get_redirect_uri() or str(request.url_for("auth_callback"))
    audience = get_api_audience()
    scopes = [f"{audience}/.default"] if audience else ["User.Read"]
    binding = secrets.token_urlsafe(32)
    try:
        auth_url, _state = await run_in_threadpool(
            manager.build_auth_url,
            browser_binding=binding,
            redirect_uri=redirect_uri,
            scopes=scopes,
            return_to=sanitize_return_to(return_to),
        )
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    response = RedirectResponse(
        url=auth_url,
        status_code=status.HTTP_302_FOUND,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    response.set_cookie(
        key=_OIDC_BINDING_COOKIE,
        value=binding,
        httponly=True,
        samesite="lax",
        secure=get_environment() != "development",
        path="/api/v1/auth",
        max_age=manager.state_ttl_seconds,
    )
    return response


@router.get("/callback", name="auth_callback")
async def auth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """Handle Entra ID OIDC callback via ``RedisMSALSessionManager`` with per-session MSAL cache."""
    if error:
        logger.warning("Entra ID OIDC callback returned error: %s", error)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Single sign-on authentication was declined or failed.",
        )
    if not code or not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing OIDC authorization code or state.",
        )

    b_auth = browser_auth()
    if b_auth is not None:
        return await run_in_threadpool(b_auth.callback, request, code, state)

    manager = _msal_session_manager()
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Entra ID SSO is not configured.",
        )

    binding = request.cookies.get(_OIDC_BINDING_COOKIE, "")
    try:
        msal_sid, msal_sess = await run_in_threadpool(
            manager.complete_auth_code_flow,
            code=code,
            state=state,
            browser_binding=binding,
        )
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    old_cookie = request.cookies.get("dd_portal_session", "")
    if old_cookie:
        session_store.revoke_session(old_cookie)

    groups = list(msal_sess.get("groups") or [])
    roles = list(msal_sess.get("roles") or [])
    session_id = session_store.create_session(
        oid=str(msal_sess.get("oid") or ""),
        email=str(msal_sess.get("email") or ""),
        name=str(msal_sess.get("name") or ""),
        department=_infer_department(groups),
        groups=groups,
        roles=roles,
        raw_token=None,
        msal_sid=msal_sid,
        ttl_seconds=manager.session_ttl_seconds,
    )

    return_to = sanitize_return_to(msal_sess.get("return_to"))
    response = RedirectResponse(url=return_to, status_code=status.HTTP_302_FOUND)
    response.delete_cookie(
        _OIDC_BINDING_COOKIE,
        path="/api/v1/auth",
        samesite="lax",
        secure=get_environment() != "development",
    )
    _issue_session_cookies(response, session_id, max_age=manager.session_ttl_seconds)
    return response


@router.get("/personas", response_model=list[MockPersona])
async def get_personas():
    """List available development mock personas (404 outside development)."""
    if not is_mock_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Mock personas are disabled in production.",
        )
    return list_mock_personas()


@router.post("/mock-login")
async def mock_login(payload: MockLoginRequest, request: Request, response: Response):
    """Authenticate as a development mock persona and set the ``dd_portal_session`` cookie."""
    if not is_mock_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Mock login is disabled when ENABLE_MOCK_AUTH is false or ENVIRONMENT is production.",
        )
    persona_id = payload.persona.strip().lower()
    if persona_id not in get_mock_personas():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown persona '{persona_id}'.",
        )
    token = f"mock-{persona_id}"
    user = await validate_token(token)
    old_cookie = request.cookies.get("dd_portal_session", "")
    if old_cookie:
        session_store.revoke_session(old_cookie)
    if demo_handoff.get_handoff_secret():
        demo_handoff.revoke_session(old_cookie)
        _issue_session_cookies(response, demo_handoff.create_session(persona_id), demo_handoff.SESSION_TTL)
    else:
        session_id = session_store.create_session(
            oid=user.oid,
            email=user.email,
            name=user.name,
            department=user.department,
            groups=user.groups,
            roles=user.roles,
            raw_token=token,
            ttl_seconds=3600,
        )
        _issue_session_cookies(response, session_id, max_age=3600)
    if not request.cookies.get("platform_theme_mode"):
        saved_theme = get_user_theme_mode(user.oid)
        if saved_theme in ("light", "dark"):
            _set_theme_cookie(response, saved_theme)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": user.to_profile(),
    }


@router.post("/demo-browser-login", include_in_schema=False)
async def demo_browser_login(
    request: Request,
    persona: str = Form(),
    open_dictionary: str = Form(""),
    table: str = Form("", max_length=255),
    theme: str = Form(""),
):
    """Sign in through Portal's Streamlit form and optionally resume a Dictionary link."""
    if not demo_handoff.get_handoff_secret():
        raise HTTPException(status_code=404)
    if request.headers.get("origin") not in get_allowed_origins():
        raise HTTPException(status_code=403, detail="Invalid sign-in origin.")
    clean_persona = persona.strip().lower()
    clean_theme = theme.strip().lower()
    if clean_theme not in {"system", "light", "dark"}:
        clean_theme = ""
    cookie_theme = (request.cookies.get("platform_theme_mode") or "").strip().lower()
    saved_theme = get_user_theme_mode(f"mock-oid-{clean_persona}") or ""
    effective_theme = (
        (saved_theme if saved_theme in ("system", "light", "dark") else "")
        or clean_theme
        or (cookie_theme if cookie_theme in ("system", "light", "dark") else "")
    )
    target = "/"
    if open_dictionary == "1":
        handoff_params = {"table": table}
        if effective_theme:
            handoff_params["theme"] = effective_theme
        target = f"{demo_handoff.HANDOFF_PATH}?{urlencode(handoff_params)}"
    response = RedirectResponse(target, status_code=303, headers=_HANDOFF_HEADERS)
    await mock_login(MockLoginRequest(persona=persona), request, response)
    if clean_theme and not saved_theme:
        set_user_theme_mode(f"mock-oid-{clean_persona}", clean_theme)
    if effective_theme:
        _set_theme_cookie(response, effective_theme)
    return response


@router.post("/logout")
async def logout(request: Request, response: Response):
    """Revoke server-side session, clear cookies, and return optional Entra RP-initiated logout URL."""
    b_auth = browser_auth()
    if b_auth is not None:
        logout_url = await run_in_threadpool(b_auth.sign_out, request, response)
        return {"status": "signed_out", "logout_url": logout_url}

    old_cookie = request.cookies.get("dd_portal_session", "")
    if old_cookie:
        csrf_cookie = request.cookies.get("dd_csrf_token", "")
        csrf_header = request.headers.get("X-CSRF-Token", "")
        rec = session_store.get_session(old_cookie)
        expected_csrf = (rec or {}).get("csrf_token") or csrf_cookie
        if (
            not csrf_cookie
            or not csrf_header
            or not hmac.compare_digest(csrf_cookie, csrf_header)
            or not hmac.compare_digest(str(expected_csrf), csrf_header)
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing or invalid CSRF token.",
            )
        msal_ref = (rec or {}).get("msal_sid") or (
            rec.get("raw_token") if rec and isinstance(rec.get("raw_token"), str) and not rec["raw_token"].startswith("mock-") else None
        )
        if msal_ref:
            mgr = _msal_session_manager()
            if mgr:
                mgr.delete_session(msal_ref)
        session_store.revoke_session(old_cookie)
        if is_mock_auth_enabled():
            demo_handoff.revoke_session(old_cookie)
    _clear_session_cookies(response)

    logout_url: Optional[str] = None
    mgr = _msal_session_manager()
    if mgr is not None and not is_mock_auth_enabled():
        redirect_uri = get_redirect_uri()
        post_logout = "/"
        if redirect_uri:
            parsed = urlsplit(redirect_uri)
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                post_logout = f"{parsed.scheme}://{parsed.netloc}/"
        logout_url = mgr.build_logout_url(post_logout)
    return {"status": "signed_out", "logout_url": logout_url}


@router.get("/demo-handoff")
async def start_demo_handoff(request: Request, table: str = "", theme: str = ""):
    """Redirect a signed-in demo user to Dictionary with a one-time code."""
    if not is_mock_auth_enabled() or not demo_handoff.get_handoff_secret():
        raise HTTPException(status_code=404)
    user = await try_get_optional_user(request)
    token = user.raw_token if user else None
    if not token or not token.startswith("mock-"):
        raise HTTPException(status_code=401, detail="Demo sign-in required")
    persona = token.removeprefix("mock-")
    if persona not in get_mock_personas():
        raise HTTPException(status_code=401, detail="Demo sign-in required")
    parts = table.split(".")
    if table and (len(table) > 255 or len(parts) != 3 or not all(map(is_valid_table_segment, parts))):
        raise HTTPException(status_code=400, detail="Invalid table identifier")
    session = request.cookies.get("dd_portal_session", "")
    code = demo_handoff.issue(persona, table, session if session.startswith(demo_handoff.SESSION_PREFIX) else "")
    params = {"demo_handoff": code}
    explicit_theme = theme.strip().lower()
    cookie_theme = (request.cookies.get("platform_theme_mode") or "").strip().lower()
    saved_theme = (get_user_theme_mode(user.oid) or "").strip().lower() if user else ""
    resolved_theme = (
        (saved_theme if saved_theme in ("system", "light", "dark") else "")
        or (explicit_theme if explicit_theme in ("system", "light", "dark") else "")
        or (cookie_theme if cookie_theme in ("system", "light", "dark") else "")
    )
    if resolved_theme:
        params["theme"] = resolved_theme
    query = urlencode(params)
    redirect_resp = RedirectResponse(f"{get_dd_app_url()}/?{query}", status_code=303, headers=_HANDOFF_HEADERS)
    if resolved_theme in ("system", "light", "dark"):
        _set_theme_cookie(redirect_resp, resolved_theme)
    return redirect_resp


@router.post("/demo-handoff/redeem")
async def redeem_demo_handoff(
    payload: DemoHandoffCode,
    response: Response,
    x_demo_handoff_key: str = Header(default=""),
):
    """Redeem a code over the internal Dictionary-to-Portal connection."""
    if not is_mock_auth_enabled() or not demo_handoff.get_handoff_secret():
        raise HTTPException(status_code=404)
    record = demo_handoff.redeem(payload.code, x_demo_handoff_key)
    if record is None:
        raise HTTPException(status_code=401, detail="Invalid or expired demo sign-in code")
    persona, table, session = record
    response.headers.update(_HANDOFF_HEADERS)
    result = {"persona": persona, "table": table, "session": session}
    saved_theme = get_user_theme_mode(f"mock-oid-{persona}")
    if saved_theme in ("system", "light", "dark"):
        result["theme_mode"] = saved_theme
    return result


@router.post("/demo-session")
async def validate_demo_session(payload: DemoSession, response: Response, x_demo_handoff_key: str = Header(default="")):
    if not is_mock_auth_enabled() or not demo_handoff.get_handoff_secret():
        raise HTTPException(status_code=404)
    if not demo_handoff.trusted_client(x_demo_handoff_key):
        raise HTTPException(status_code=401)
    persona = demo_handoff.session_persona(payload.session)
    if not persona:
        raise HTTPException(status_code=401, detail="Expired demo session")
    response.headers.update(_HANDOFF_HEADERS)
    result = {"persona": persona}
    saved_theme = get_user_theme_mode(f"mock-oid-{persona}")
    if saved_theme in ("system", "light", "dark"):
        result["theme_mode"] = saved_theme
    return result


@router.post("/demo-session/theme")
async def update_demo_session_theme(
    payload: DemoSessionTheme,
    response: Response,
    x_demo_handoff_key: str = Header(default=""),
):
    """Persist a Dictionary theme preference change onto the active Portal demo user."""
    if not is_mock_auth_enabled() or not demo_handoff.get_handoff_secret():
        raise HTTPException(status_code=404)
    if not demo_handoff.trusted_client(x_demo_handoff_key):
        raise HTTPException(status_code=401)
    persona = demo_handoff.session_persona(payload.session)
    if not persona:
        raise HTTPException(status_code=401, detail="Expired demo session")
    mode = set_user_theme_mode(f"mock-oid-{persona}", payload.theme_mode)
    response.headers.update(_HANDOFF_HEADERS)
    return {"theme_mode": mode}


@router.post("/demo-session/logout")
async def logout_demo_session(payload: DemoSession, response: Response, x_demo_handoff_key: str = Header(default="")):
    if not is_mock_auth_enabled() or not demo_handoff.get_handoff_secret():
        raise HTTPException(status_code=404)
    if not demo_handoff.trusted_client(x_demo_handoff_key):
        raise HTTPException(status_code=401)
    demo_handoff.revoke_session(payload.session)
    response.headers.update(_HANDOFF_HEADERS)
    return {"status": "signed_out"}


@router.get("/me", response_model=UserProfile)
async def get_me(user: AuthenticatedUser = Depends(get_current_user)):
    """Return the authenticated caller's resolved profile and effective/simulated groups."""
    return user.to_profile()

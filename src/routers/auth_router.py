"""Authentication routes (Entra ID OIDC BFF flow, session/CSRF cookies, and dev personas)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Optional
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from src.auth import (
    get_mock_personas,
    AuthenticatedUser,
    get_current_user,
    list_mock_personas,
    try_get_optional_user,
    validate_token,
)
from src.config import (
    get_api_audience,
    get_client_id,
    get_client_secret,
    get_dd_app_url,
    get_environment,
    get_redirect_uri,
    get_state_signing_key,
    get_tenant_id,
    is_mock_auth_enabled,
)
from src.models import MockLoginRequest, MockPersona, UserProfile
from src.services import demo_handoff, session_store
from src.services.dd_client import is_valid_table_segment
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from src.platform_auth import browser_auth

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_OIDC_STATE_COOKIE = "dd_oidc_state"
_OIDC_STATE_TTL = 300
_HANDOFF_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_CONSUMED_OIDC_STATES: dict[str, float] = {}


def sanitize_return_to(raw: Optional[str]) -> str:
    """Restrict post-login ``return_to`` redirects strictly to same-origin relative paths."""
    if not raw or not isinstance(raw, str):
        return "/"
    trimmed = raw.strip()
    if (
        not trimmed.startswith("/")
        or trimmed.startswith("//")
        or "\\" in trimmed
        or any(ch in trimmed for ch in ("\r", "\n", "\x00"))
    ):
        return "/"
    parsed = urlsplit(trimmed)
    if parsed.scheme or parsed.netloc:
        return "/"
    return trimmed


class DemoHandoffCode(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class DemoSession(BaseModel):
    session: str = Field(pattern=r"^demo-session-[A-Za-z0-9_-]{43}$")


def _b64url(data: bytes) -> str:
    """Encode bytes as unpadded URL-safe base64."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_oidc_state(payload: dict) -> str:
    """Serialize and HMAC-sign an OIDC login state payload for cookie storage."""
    raw = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64url(hmac.new(get_state_signing_key(), raw.encode("ascii"), hashlib.sha256).digest())
    return f"{raw}.{sig}"


def _verify_oidc_state(cookie_val: str, expected_state: str) -> dict:
    """Verify the signed ``dd_oidc_state`` cookie, expiration, and CSRF ``state`` parameter."""
    if not cookie_val or "." not in cookie_val:
        raise ValueError("Missing or malformed OIDC state cookie")
    raw, sig = cookie_val.rsplit(".", 1)
    expected_sig = _b64url(
        hmac.new(get_state_signing_key(), raw.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig, expected_sig):
        raise ValueError("Invalid OIDC state signature")
    padded = raw + "=" * (-len(raw) % 4)
    payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < int(time.time()):
        raise ValueError("Expired OIDC state")
    cookie_state = str(payload.get("state", ""))
    if not cookie_state or not hmac.compare_digest(cookie_state, expected_state):
        raise ValueError("Mismatched OIDC state")
    return payload


def _issue_session_cookies(response: Response, token: str, max_age: int = 3600) -> None:
    """Set ``dd_portal_session`` (HttpOnly) and ``dd_csrf_token`` cookies with env-aware flags."""
    is_prod = get_environment() == "production"
    csrf_token = secrets.token_urlsafe(32)
    response.set_cookie(
        key="dd_portal_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        path="/",
        max_age=max_age,
    )
    response.set_cookie(
        key="dd_csrf_token",
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=is_prod,
        path="/",
        max_age=max_age,
    )


def _clear_session_cookies(response: Response) -> None:
    """Expire both ``dd_portal_session`` and ``dd_csrf_token`` cookies."""
    is_prod = get_environment() == "production"
    response.delete_cookie("dd_portal_session", path="/", samesite="lax", secure=is_prod)
    response.delete_cookie("dd_csrf_token", path="/", samesite="lax", secure=is_prod)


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
    """Initiate Entra ID OIDC Authorization Code + PKCE flow with signed state cookie."""
    auth = browser_auth()
    if auth is not None:
        return await run_in_threadpool(auth.login, return_to)
    tenant_id = get_tenant_id()
    client_id = get_client_id()
    client_secret = get_client_secret()
    if not tenant_id or not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Entra ID SSO is not configured.",
        )

    redirect_uri = get_redirect_uri() or str(request.url_for("auth_callback"))
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = _b64url(hashlib.sha256(code_verifier.encode("ascii")).digest())
    safe_return = sanitize_return_to(return_to)

    audience = get_api_audience()
    scopes = ["openid", "profile", "email"]
    if audience:
        scopes.append(f"{audience}/.default")

    signed_state = _sign_oidc_state(
        {
            "state": state,
            "nonce": nonce,
            "verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "return_to": safe_return,
            "exp": int(time.time()) + _OIDC_STATE_TTL,
        }
    )
    authorize_params = urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "response_mode": "query",
            "scope": " ".join(scopes),
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    authorize_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/authorize?{authorize_params}"
    response = RedirectResponse(url=authorize_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key=_OIDC_STATE_COOKIE,
        value=signed_state,
        httponly=True,
        samesite="lax",
        secure=get_environment() == "production",
        path="/api/v1/auth",
        max_age=_OIDC_STATE_TTL,
    )
    return response


@router.get("/callback", name="auth_callback")
async def auth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """Handle Entra ID OIDC callback, exchange auth code with PKCE, and issue isolated session cookies."""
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

    auth = browser_auth()
    if auth is not None:
        return await run_in_threadpool(auth.callback, request, code, state)
    tenant_id = get_tenant_id()
    client_id = get_client_id()
    client_secret = get_client_secret()
    if not tenant_id or not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Entra ID SSO is not configured.",
        )

    try:
        state_payload = _verify_oidc_state(request.cookies.get(_OIDC_STATE_COOKIE, ""), state)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OIDC login state.",
        ) from exc

    now_ts = time.time()
    for stale_k in [k for k, exp_ts in _CONSUMED_OIDC_STATES.items() if exp_ts <= now_ts]:
        _CONSUMED_OIDC_STATES.pop(stale_k, None)
    if state in _CONSUMED_OIDC_STATES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OIDC login state has already been used.",
        )
    _CONSUMED_OIDC_STATES[state] = float(state_payload.get("exp", now_ts + _OIDC_STATE_TTL))

    redirect_uri = str(state_payload.get("redirect_uri") or get_redirect_uri() or str(request.url_for("auth_callback")))
    code_verifier = str(state_payload.get("verifier", ""))
    expected_nonce = str(state_payload.get("nonce", ""))
    return_to = sanitize_return_to(state_payload.get("return_to"))

    token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            token_resp = await client.post(
                token_url,
                data={
                    "grant_type": "authorization_code",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": code_verifier,
                },
            )
            token_resp.raise_for_status()
            token_data = token_resp.json()
    except Exception as exc:
        logger.warning("Entra ID token exchange failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to complete token exchange with Entra ID.",
        ) from exc

    id_token = token_data.get("id_token") if isinstance(token_data, dict) else None
    access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
    id_user: Optional[AuthenticatedUser] = None
    if id_token:
        try:
            id_user = await validate_token(id_token, audience_override=client_id, expected_nonce=expected_nonce)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid OIDC ID token.",
            ) from exc

    session_user: Optional[AuthenticatedUser] = None
    session_raw_token: Optional[str] = None
    for candidate in (access_token, id_token):
        if not candidate:
            continue
        try:
            session_user = await validate_token(candidate)
            session_raw_token = candidate
            break
        except ValueError:
            continue

    if not session_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Entra ID response did not include a valid portal session token.",
        )

    if id_user is not None and id_user.oid != session_user.oid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="OIDC ID token and access token subject mismatch.",
        )

    raw_expires = token_data.get("expires_in", 3600)
    try:
        max_age = max(60, min(int(raw_expires), 86400))
    except (TypeError, ValueError):
        max_age = 3600

    # Revoke any previous session before issuing a fresh cryptographic session ID
    old_cookie = request.cookies.get("dd_portal_session", "")
    if old_cookie:
        session_store.revoke_session(old_cookie)

    session_id = session_store.create_session(
        oid=session_user.oid,
        email=session_user.email,
        name=session_user.name,
        department=session_user.department,
        groups=session_user.groups,
        roles=session_user.roles,
        raw_token=session_raw_token,
        ttl_seconds=max_age,
    )

    response = RedirectResponse(url=return_to, status_code=status.HTTP_302_FOUND)
    response.delete_cookie(
        _OIDC_STATE_COOKIE,
        path="/api/v1/auth",
        samesite="lax",
        secure=get_environment() == "production",
    )
    _issue_session_cookies(response, session_id, max_age=max_age)
    return response


@router.get("/personas", response_model=list[MockPersona])
async def get_personas():
    """List available development mock personas.

    Raises:
        HTTPException: 404 when mock authentication is disabled (e.g., in production).
    """
    if not is_mock_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Mock personas are disabled in production.",
        )
    return list_mock_personas()


@router.post("/mock-login")
async def mock_login(payload: MockLoginRequest, request: Request, response: Response):
    """Authenticate as a development mock persona and set the ``dd_portal_session`` cookie.

    Security invariant: strictly rejected with 403 whenever ``is_mock_auth_enabled()``
    is False (production or ``ENABLE_MOCK_AUTH=false``).

    Raises:
        HTTPException: 403 if mock auth is disabled; 404 if the persona ID is unknown.
    """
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
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": user.to_profile(),
    }


@router.post("/logout")
async def logout(request: Request, response: Response):
    """Revoke server-side session, clear cookies, and return optional Entra RP-initiated logout URL."""
    auth = browser_auth()
    if auth is not None:
        logout_url = await run_in_threadpool(auth.sign_out, request, response)
        return {"status": "signed_out", "logout_url": logout_url}
    old_cookie = request.cookies.get("dd_portal_session", "")
    if old_cookie:
        session_store.revoke_session(old_cookie)
        if is_mock_auth_enabled():
            demo_handoff.revoke_session(old_cookie)
    _clear_session_cookies(response)

    logout_url: Optional[str] = None
    tenant_id = get_tenant_id()
    client_id = get_client_id()
    if tenant_id and client_id and not is_mock_auth_enabled():
        redirect_uri = get_redirect_uri()
        post_logout = "/"
        if redirect_uri:
            parsed = urlsplit(redirect_uri)
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                post_logout = f"{parsed.scheme}://{parsed.netloc}/"
        logout_url = (
            f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/logout?"
            + urlencode({"post_logout_redirect_uri": post_logout})
        )
    return {"status": "signed_out", "logout_url": logout_url}


@router.get("/demo-handoff")
async def start_demo_handoff(request: Request, table: str = ""):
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
    query = urlencode({"demo_handoff": code})
    return RedirectResponse(f"{get_dd_app_url()}/?{query}", status_code=303, headers=_HANDOFF_HEADERS)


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
    return {"persona": persona, "table": table, "session": session}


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
    return {"persona": persona}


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

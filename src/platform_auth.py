"""Shared Entra browser authentication and delegated Dictionary access."""

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from src.config import (
    get_client_id, get_client_secret, get_dd_api_url, get_dd_app_url, get_environment,
    get_platform_dictionary_scope, get_redirect_uri, get_tenant_id, platform_auth_enabled,
)


def browser_auth():
    if not platform_auth_enabled():
        return None
    from platform_core.browser_auth import configure_browser_auth

    scope = get_platform_dictionary_scope()
    if not scope:
        raise RuntimeError("PLATFORM_AUTH_DICTIONARY_SCOPE is required for Portal Entra sign-in.")
    if get_environment() != "development" and not (
        get_dd_api_url().startswith("https://") and get_dd_app_url().startswith("https://")
    ):
        raise RuntimeError("HTTPS Dictionary API and browser URLs are required for Portal Entra sign-in.")
    return configure_browser_auth(
        "data-portal", get_tenant_id(), get_client_id(), get_client_secret(), get_redirect_uri(),
        scopes=(scope,), csrf_cookie="dd_csrf_token",
    )


async def dictionary_access_token(user) -> str | None:
    auth = browser_auth()
    if auth is None:
        return user.raw_token
    scope = get_platform_dictionary_scope()
    if not user.browser_session_id:
        if not user.raw_token:
            return None
        from platform_core.auth import AuthError, EntraJWTValidator
        from src.config import get_api_audience

        issuer = EntraJWTValidator(
            tenant_id=get_tenant_id(), allowed_audiences=[get_api_audience()],
            client_id=get_client_id(), client_secret=get_client_secret(),
        )
        try:
            return (await issuer.exchange_obo_token(user.raw_token, [scope])).get("access_token")
        except AuthError:
            return None
    result = await run_in_threadpool(
        auth.manager.acquire_token_silent, user.browser_session_id, (scope,), expected_oid=user.oid
    )
    return result.get("access_token") if result else None


async def browser_session(request, *, require_csrf: bool = False):
    auth = browser_auth()
    if auth is None:
        return None
    session_id = request.cookies.get(auth.session_cookie, "")
    record = await run_in_threadpool(auth.manager.get_session, session_id)
    if record and require_csrf and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        valid = await run_in_threadpool(
            auth.manager.verify_csrf_token, session_id, request.headers.get("X-CSRF-Token")
        )
        if not valid:
            raise HTTPException(403, "Missing or invalid CSRF token.")
    if record:
        record["groups"] = await auth.groups(record)
    return record

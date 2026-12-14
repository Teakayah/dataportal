"""Optional Table Data API client for Data Portal Discovery-to-API self-service UX."""
from __future__ import annotations

import os
from typing import Any

from platform_core.config import is_mock_auth_enabled
from platform_core.table_api_client import (
    build_consumer_snippets,
    clear_published_apis_cache,
    fetch_authorized_published_apis,
    get_table_api_base_url,
    request_api_publication,
)

__all__ = [
    "build_consumer_snippets",
    "clear_published_apis_cache",
    "fetch_authorized_published_apis",
    "get_table_api_base_url",
    "request_api_publication",
    "table_api_access_token",
]


def table_api_access_token(user: Any) -> str | None:
    """Resolve a Table Data API-scoped token (never forwards internal session IDs or wrong-audience tokens)."""
    explicit = getattr(user, "table_api_token", None)
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    if is_mock_auth_enabled():
        raw = getattr(user, "raw_token", None)
        if isinstance(raw, str) and raw.strip() and not raw.strip().startswith(("sid-", "msal-")):
            return raw.strip()
        return None

    from src.platform_auth import browser_auth

    auth = browser_auth()
    scope = os.getenv("PLATFORM_AUTH_TABLE_API_SCOPE", "").strip()
    browser_sid = getattr(user, "browser_session_id", None)
    oid = getattr(user, "oid", None)
    if auth is not None:
        if scope and browser_sid:
            result = auth.manager.acquire_token_silent(browser_sid, (scope,), expected_oid=oid)
            tok = result.get("access_token") if isinstance(result, dict) else None
            if isinstance(tok, str) and tok.strip():
                return tok.strip()
        return None

    raw = getattr(user, "raw_token", None)
    if isinstance(raw, str) and raw.strip() and not raw.strip().startswith(("sid-", "msal-")):
        return raw.strip()
    return None

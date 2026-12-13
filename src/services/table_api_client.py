"""Optional Table Data API client for Data Portal Discovery-to-API self-service UX."""
from __future__ import annotations

from typing import Any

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
    """Extract the signed-in caller bearer token for Table Data API requests."""
    raw = getattr(user, "raw_token", None)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None

"""Environment-driven configuration accessors for Data Portal (backed by ``platform_core.config``)."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

from platform_core.config import (
    ConfigError,
    get_api_audience as _pc_get_api_audience,
    get_client_id,
    get_environment,
    get_redis_url,
    get_tenant_id,
    is_airgapped_mode,
    is_mock_auth_enabled,
    validate_auth_config,
)
from platform_core.middleware import build_cors_origins

BASE_DIR = Path(__file__).resolve().parent.parent

_EPHEMERAL_STATE_SECRET = secrets.token_bytes(32)
_DEV_DEFAULT_ORIGINS = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:8501",
    "http://127.0.0.1:8501",
]


def get_git_sha() -> str:
    """Return the build commit SHA from ``GIT_SHA`` (default: ``'unknown'``)."""
    return os.getenv("GIT_SHA", "unknown").strip() or "unknown"


def is_demo_mode() -> bool:
    """Return whether demo seed data mode is enabled via ``DEMO_DATA``."""
    return os.getenv("DEMO_DATA", "true").strip().lower() == "true"


def get_client_secret() -> str:
    """Return the Entra ID client secret from ``CLIENT_SECRET``."""
    return os.getenv("CLIENT_SECRET", "").strip()


def get_api_audience() -> str:
    """Return the expected JWT audience, falling back to ``CLIENT_ID`` when ``API_AUDIENCE`` is unset."""
    return _pc_get_api_audience() or get_client_id()


def platform_auth_enabled() -> bool:
    return not is_mock_auth_enabled() and os.getenv("PLATFORM_AUTH_ENABLED", "").strip().lower() == "true"


def get_platform_dictionary_scope() -> str:
    return os.getenv("PLATFORM_AUTH_DICTIONARY_SCOPE", "").strip()


def get_platform_api_scope() -> str:
    return os.getenv("PLATFORM_AUTH_API_SCOPE", "Portal.Access").strip() or "Portal.Access"


def get_redirect_uri() -> str:
    """Return the OAuth2 redirect URI from ``REDIRECT_URI``."""
    return os.getenv("REDIRECT_URI", "http://localhost:8000/api/v1/auth/callback").strip()


def parse_group_set(raw: str) -> frozenset[str]:
    """Parse a comma-separated list of security group IDs/names into a ``frozenset``."""
    return frozenset(g.strip() for g in raw.split(",") if g.strip())


def get_admin_groups() -> frozenset[str]:
    """Return the set of Entra group IDs/names granted portal administrator privileges."""
    return parse_group_set(os.getenv("ADMIN_GROUPS", "admin_group,mock_admin_group"))


def get_editor_groups() -> frozenset[str]:
    """Return the set of Entra group IDs/names granted editor privileges."""
    return parse_group_set(
        os.getenv(
            "EDITOR_GROUPS",
            "editor_group,finance_group,research_group,hr_group,it_group,admin_group,mock_admin_group",
        )
    )


def get_duckdb_catalog_path() -> str:
    """Return the filesystem path to the shared Data Dictionary DuckDB catalog (``dict.duckdb``)."""
    return os.getenv("DUCKDB_CATALOG_PATH", str(BASE_DIR / "data" / "dict.duckdb"))


def get_user_data_path() -> str:
    """Return the filesystem path to the portal's RO DuckDB snapshot file."""
    snap = os.getenv("PORTAL_SNAPSHOT_PATH", "").strip()
    if snap:
        return snap
    return os.getenv("USER_DATA_PATH", str(BASE_DIR / "data" / "portal_snapshot.duckdb"))


def get_sync_interval_seconds() -> float:
    """Return the background sync worker polling interval in seconds."""
    raw = os.getenv("SYNC_WORKER_INTERVAL_SECONDS", "5.0").strip()
    try:
        return max(0.5, float(raw))
    except ValueError:
        return 5.0


def get_databricks_warehouse_config() -> dict[str, str]:
    """Return Databricks SQL Warehouse sink connection settings if configured."""
    return {
        "server_hostname": os.getenv("DATABRICKS_SERVER_HOSTNAME", "").strip(),
        "http_path": os.getenv("DATABRICKS_HTTP_PATH", "").strip(),
        "access_token": os.getenv("DATABRICKS_TOKEN", "").strip(),
        "catalog": os.getenv("DATABRICKS_CATALOG", "").strip(),
        "schema": os.getenv("DATABRICKS_SCHEMA", "").strip(),
    }


def get_portal_api_url() -> str:
    """Return the Portal REST API base URL for UI/brand client consumption."""
    return os.getenv("PORTAL_API_URL", "").strip().rstrip("/")


def get_dd_app_url() -> str:
    """Return the base URL for the companion Data Dictionary UI, without a trailing slash."""
    return os.getenv("DD_APP_URL", "http://localhost:8501").rstrip("/")


def get_dd_api_url() -> str:
    """Return the base URL for the companion Data Dictionary REST API, or empty string if unconfigured."""
    return os.getenv("DD_API_URL", "").strip().rstrip("/")


def get_dd_demo_personas_path() -> str:
    """Enable shared demo identities only when development mock auth is enabled."""
    return os.getenv("DD_DEMO_PERSONAS_PATH", "").strip() if is_mock_auth_enabled() else ""


def dictionary_api_required() -> bool:
    return (
        bool(get_dd_demo_personas_path())
        or os.getenv("DD_API_REQUIRED", "").strip().lower() == "true"
        or platform_auth_enabled()
        or (bool(get_dd_api_url()) and get_environment() != "development")
    )


def get_allowed_origins() -> list[str]:
    """Return allowed CORS origins strictly in development; always ``[]`` outside development."""
    raw = os.getenv("ALLOWED_ORIGINS", "")
    if raw:
        if get_environment() != "development":
            return []
        return [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
    if get_environment() == "development":
        cors_env = os.getenv("CORS_ORIGINS", "")
        if cors_env:
            return build_cors_origins()
        return list(_DEV_DEFAULT_ORIGINS)
    return build_cors_origins()


def get_state_signing_key() -> bytes:
    """Return a domain-separated HMAC key for signing short-lived OIDC state cookies."""
    client_secret = get_client_secret()
    if client_secret:
        return hmac.new(client_secret.encode("utf-8"), b"dd-oidc-state", hashlib.sha256).digest()
    return _EPHEMERAL_STATE_SECRET


def get_pbi_credentials() -> tuple[str, str, str]:
    """Return ``(tenant_id, client_id, client_secret)`` for Power BI Service Principal sync."""
    return (
        os.getenv("PBI_TENANT_ID", "").strip(),
        os.getenv("PBI_CLIENT_ID", "").strip(),
        os.getenv("PBI_CLIENT_SECRET", "").strip(),
    )


def get_assistant_llm_endpoint() -> tuple[str, str]:
    """Return ``(endpoint_url, api_key)`` for optional guided assistant LLM summary enrichment."""
    return (
        os.getenv("ASSISTANT_LLM_ENDPOINT", "").strip(),
        os.getenv("ASSISTANT_LLM_API_KEY", "").strip(),
    )


__all__ = [
    "BASE_DIR",
    "ConfigError",
    "dictionary_api_required",
    "get_admin_groups",
    "get_allowed_origins",
    "get_api_audience",
    "get_assistant_llm_endpoint",
    "get_client_id",
    "get_client_secret",
    "get_databricks_warehouse_config",
    "get_dd_api_url",
    "get_dd_app_url",
    "get_dd_demo_personas_path",
    "get_duckdb_catalog_path",
    "get_editor_groups",
    "get_environment",
    "get_git_sha",
    "get_pbi_credentials",
    "get_platform_api_scope",
    "get_platform_dictionary_scope",
    "get_portal_api_url",
    "get_redirect_uri",
    "get_redis_url",
    "get_state_signing_key",
    "get_sync_interval_seconds",
    "get_tenant_id",
    "get_user_data_path",
    "is_airgapped_mode",
    "is_demo_mode",
    "is_mock_auth_enabled",
    "parse_group_set",
    "platform_auth_enabled",
    "validate_auth_config",
]

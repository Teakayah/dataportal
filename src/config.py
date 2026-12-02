"""Environment-driven configuration accessors for Data Portal."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

_EPHEMERAL_STATE_SECRET = secrets.token_bytes(32)
_DEV_DEFAULT_ORIGINS = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def get_environment() -> str:
    """Return the normalized runtime environment name (default: ``'development'``)."""
    return os.getenv("ENVIRONMENT", "development").strip().lower()


def get_git_sha() -> str:
    """Return the build commit SHA from ``GIT_SHA`` (default: ``'unknown'``)."""
    return os.getenv("GIT_SHA", "unknown").strip() or "unknown"


def is_mock_auth_enabled() -> bool:
    """Return whether development mock-persona authentication is enabled.

    Security invariant: mock auth is strictly gated to ``ENVIRONMENT=development``
    and ``ENABLE_MOCK_AUTH=true``, ensuring production never accepts mock tokens.
    """
    return (
        os.getenv("ENABLE_MOCK_AUTH", "true").strip().lower() == "true"
        and get_environment() == "development"
    )


def is_demo_mode() -> bool:
    """Return whether demo seed data mode is enabled via ``DEMO_DATA``."""
    return os.getenv("DEMO_DATA", "true").strip().lower() == "true"


def get_tenant_id() -> str:
    """Return the Microsoft Entra ID tenant identifier from ``TENANT_ID``."""
    return os.getenv("TENANT_ID", "").strip()


def get_client_id() -> str:
    """Return the Entra ID application (client) ID from ``CLIENT_ID``."""
    return os.getenv("CLIENT_ID", "").strip()


def get_client_secret() -> str:
    """Return the Entra ID client secret from ``CLIENT_SECRET``."""
    return os.getenv("CLIENT_SECRET", "").strip()


def get_api_audience() -> str:
    """Return the expected JWT audience, falling back to ``CLIENT_ID`` when ``API_AUDIENCE`` is unset."""
    return os.getenv("API_AUDIENCE", "").strip() or get_client_id()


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
    """Return the filesystem path to the portal's DuckDB persistence file (``portal_user_data.duckdb``)."""
    return os.getenv("USER_DATA_PATH", str(BASE_DIR / "data" / "portal_user_data.duckdb"))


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
    )


def get_allowed_origins() -> list[str]:
    """Return allowed CORS origins parsed from ``ALLOWED_ORIGINS``.

    Wildcard ``*`` entries are stripped so credentials are never paired with ``*``.
    Defaults to local development origins in ``development`` and ``[]`` otherwise.
    """
    raw = os.getenv("ALLOWED_ORIGINS", "")
    origins = [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
    if origins:
        return origins
    if get_environment() == "development" and "*" not in raw:
        return list(_DEV_DEFAULT_ORIGINS)
    return []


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

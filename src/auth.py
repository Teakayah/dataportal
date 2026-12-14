"""Entra ID PyJWT authentication via ``platform_core.auth``, dev mock personas, and admin simulator."""
from __future__ import annotations

import hmac
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx
from fastapi import Header, HTTPException, Request, status
from platform_core.auth import (
    MOCK_PERSONAS as PLATFORM_MOCK_PERSONAS,
    ROLES,
    AuthError,
    AuthorizationError,
    EntraJWTValidator,
    IdentityProviderUnavailable,
    check_user_roles,
    resolve_mock_persona,
    sanitize_return_to,
)

from src.config import (
    get_admin_groups,
    get_api_audience,
    get_client_id,
    get_client_secret,
    get_dd_demo_personas_path,
    get_editor_groups,
    get_platform_api_scope,
    get_tenant_id,
    is_mock_auth_enabled,
)
from src.db import get_runtime
from src.models import MockPersona, UserProfile
from src.platform_auth import browser_auth, browser_session
from src.services import demo_handoff, session_store

logger = logging.getLogger(__name__)

ALL_ADMIN_ROLES = frozenset(
    {
        "operations_viewer",
        "service_operator",
        "brand_administrator",
        "access_approver",
        "admin",
    }
)

MOCK_ROLE_TOKENS: dict[str, dict[str, Any]] = {
    "ops-viewer": {
        "id": "ops-viewer",
        "name": "Operations Viewer",
        "email": "ops.viewer@research-org.ca",
        "department": "Platform Operations",
        "groups": ["all_employees"],
        "roles": ["operations_viewer"],
    },
    "service-operator": {
        "id": "service-operator",
        "name": "Service Operator",
        "email": "service.operator@research-org.ca",
        "department": "Platform Operations",
        "groups": ["all_employees"],
        "roles": ["service_operator"],
    },
    "brand-admin": {
        "id": "brand-admin",
        "name": "Brand Administrator",
        "email": "brand.admin@research-org.ca",
        "department": "Brand & Communications",
        "groups": ["all_employees"],
        "roles": ["brand_administrator"],
    },
    "access-approver": {
        "id": "access-approver",
        "name": "Access Approver",
        "email": "access.approver@research-org.ca",
        "department": "Data Stewardship",
        "groups": ["all_employees"],
        "roles": ["access_approver"],
    },
}

MOCK_PERSONAS: dict[str, dict[str, Any]] = {
    "finance": {
        "id": "finance",
        "label": "Finance",
        "name": "Finance Analyst",
        "email": "finance.user@research-org.ca",
        "department": "Finance",
        "groups": ["finance_group", "all_employees", "SELECT_ALL_USERS"],
        "description": "Grant awards, budget periods, encumbrances, and fund balance analytics.",
    },
    "research": {
        "id": "research",
        "label": "Research",
        "name": "Research Scientist",
        "email": "research.user@research-org.ca",
        "department": "Research",
        "groups": ["research_group", "all_employees", "SELECT_ALL_USERS"],
        "description": "Research portfolio, grant applications, experiment runs, and publication outputs.",
    },
    "hr": {
        "id": "hr",
        "label": "HR",
        "name": "People Partner",
        "email": "hr.user@research-org.ca",
        "department": "HR",
        "groups": ["hr_group", "all_employees", "SELECT_ALL_USERS"],
        "description": "Confidential People & Culture dashboards, headcount, and compensation insights.",
    },
    "it": {
        "id": "it",
        "label": "IT",
        "name": "Technology Operations",
        "email": "it.user@research-org.ca",
        "department": "IT",
        "groups": ["it_group", "all_employees", "SELECT_ALL_USERS"],
        "description": "Technology operations, cloud FinOps, ETL pipelines, and catalog sync logs.",
    },
    "admin": {
        "id": "admin",
        "label": "Admin",
        "name": "Demo Administrator",
        "email": "admin@research-org.ca",
        "department": "Data Stewardship",
        "groups": [
            "finance_group",
            "research_group",
            "hr_group",
            "it_group",
            "SELECT_ALL_USERS",
            "finance_dept_id",
            "all_employees_id",
            "all_employees",
            "mock_admin_group",
            "admin_group",
        ],
        "description": "Full access across research-org dashboards, business definitions, and stewardship tools.",
    },
}

_VALIDATOR_CACHE: dict[tuple[str, tuple[str, ...], str, str], EntraJWTValidator] = {}


@dataclass
class AuthenticatedUser:
    """Resolved caller identity, Entra group memberships, and optional simulated group view."""

    oid: str
    email: str
    name: str
    department: str
    groups: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)
    simulated_groups: Optional[list[str]] = None
    raw_token: Optional[str] = None
    browser_session_id: Optional[str] = field(default=None, repr=False)

    @property
    def is_admin(self) -> bool:
        """Return True when the user's real groups intersect ``ADMIN_GROUPS`` or ``admin`` role is present."""
        return "admin" in self.roles or not get_admin_groups().isdisjoint(self.groups)

    @property
    def effective_roles(self) -> list[str]:
        """Return effective administrative roles (``admin`` expands to all scoped roles)."""
        if self.is_admin:
            return sorted(ALL_ADMIN_ROLES | set(self.roles))
        return sorted(set(self.roles))

    @property
    def primary_admin_role(self) -> str:
        """Return the caller's primary role label for audit logging."""
        if self.is_admin:
            return "admin"
        eff = self.effective_roles
        return eff[0] if eff else "user"

    @property
    def is_editor(self) -> bool:
        """Return True when the user is an admin or their real groups intersect ``EDITOR_GROUPS``."""
        return self.is_admin or not get_editor_groups().isdisjoint(self.groups)

    @property
    def effective_groups(self) -> list[str]:
        """Return ``simulated_groups`` when admin simulation is active, otherwise real ``groups``."""
        if self.simulated_groups is not None:
            return self.simulated_groups
        return self.groups

    @property
    def is_simulating(self) -> bool:
        """Return True when an administrator has supplied ``X-Simulate-Groups``."""
        return self.simulated_groups is not None

    def has_role(self, *allowed_roles: str) -> bool:
        return "admin" in self.effective_roles or not set(allowed_roles).isdisjoint(self.effective_roles)

    def to_profile(self) -> UserProfile:
        """Convert this authenticated user context into a public :class:`UserProfile` schema."""
        return UserProfile(
            oid=self.oid,
            email=self.email,
            name=self.name,
            department=self.department,
            groups=self.groups,
            effective_groups=self.effective_groups,
            simulated_groups=self.simulated_groups,
            is_admin=self.is_admin,
            is_editor=self.is_editor,
            is_simulating=self.is_simulating,
            roles=self.effective_roles,
        )


def list_mock_personas() -> list[MockPersona]:
    """Return all configured development mock personas with computed admin flags."""
    admin_groups = get_admin_groups()
    return [
        MockPersona(
            id=p["id"],
            label=p["label"],
            name=p["name"],
            email=p["email"],
            department=p["department"],
            groups=p["groups"],
            is_admin=not admin_groups.isdisjoint(p["groups"]),
            description=p["description"],
        )
        for p in get_mock_personas().values()
    ]


def get_mock_personas() -> dict[str, dict[str, Any]]:
    path = get_dd_demo_personas_path()
    if not path:
        return MOCK_PERSONAS
    with open(path, encoding="utf-8") as file:
        personas = json.load(file)
    return {
        key: {
            "id": key,
            **persona,
            "description": persona.get("description") or MOCK_PERSONAS.get(key, {}).get("description", ""),
        }
        for key, persona in personas.items()
    }


def _infer_department(groups: list[str]) -> str:
    """Infer a display department label from security group memberships when no claim is present."""
    mapping = [
        ("finance_group", "Finance"),
        ("research_group", "Research"),
        ("hr_group", "HR"),
        ("it_group", "IT"),
        ("admin_group", "Data Stewardship"),
    ]
    gset = set(groups)
    for key, dept in mapping:
        if key in gset:
            return dept
    return "General"


def _get_jwt_validator(tenant_id: str, audience: str) -> EntraJWTValidator:
    client_id = get_client_id()
    client_secret = get_client_secret()
    cache_key = (tenant_id, (audience,), client_id, client_secret)
    validator = _VALIDATOR_CACHE.get(cache_key)
    if validator is None:
        validator = EntraJWTValidator(
            tenant_id=tenant_id,
            allowed_audiences=[audience],
            client_id=client_id,
            client_secret=client_secret,
        )
        _VALIDATOR_CACHE[cache_key] = validator
    return validator


def _resolve_session_token(token: str) -> AuthenticatedUser:
    """Resolve an opaque portal session token from the Redis session store."""
    rec = session_store.get_session(token)
    if not rec:
        raise ValueError("Expired or invalid session")
    raw_tok = rec.get("raw_token")
    if isinstance(raw_tok, str) and raw_tok.startswith("mock-") and not is_mock_auth_enabled():
        session_store.revoke_session(token)
        raise ValueError("Mock sessions are disabled outside development mode")
    return AuthenticatedUser(
        oid=rec["oid"],
        email=rec["email"],
        name=rec["name"],
        department=rec["department"],
        groups=list(rec["groups"]),
        roles=list(rec["roles"]),
        raw_token=raw_tok,
    )


def _resolve_mock_token(token: str) -> AuthenticatedUser:
    """Resolve a ``mock-<persona>`` sentinel token when mock auth is enabled."""
    persona_key = token[5:].strip().lower()
    role_mock = MOCK_ROLE_TOKENS.get(persona_key)
    if role_mock:
        return AuthenticatedUser(
            oid=f"mock-oid-{role_mock['id']}",
            email=role_mock["email"],
            name=role_mock["name"],
            department=role_mock["department"],
            groups=list(role_mock["groups"]),
            roles=list(role_mock["roles"]),
            raw_token=token,
        )
    persona = get_mock_personas().get(persona_key)
    if persona:
        roles = ["admin"] if not get_admin_groups().isdisjoint(persona["groups"]) else []
        return AuthenticatedUser(
            oid=f"mock-oid-{persona['id']}",
            email=persona["email"],
            name=persona["name"],
            department=persona["department"],
            groups=list(persona["groups"]),
            roles=roles,
            raw_token=token,
        )
    platform_user = resolve_mock_persona(token)
    if platform_user is not None:
        return AuthenticatedUser(
            oid=platform_user.oid,
            email=platform_user.email,
            name=platform_user.name,
            department=platform_user.department or _infer_department(list(platform_user.groups)),
            groups=list(platform_user.groups),
            roles=list(platform_user.roles),
            raw_token=token,
        )
    raise ValueError(f"Unknown mock persona: {persona_key}")


async def _validate_entra_token(
    token: str,
    *,
    audience_override: Optional[str] = None,
    expected_nonce: Optional[str] = None,
) -> AuthenticatedUser:
    """Validate an Entra ID JWT and resolve any Graph group overage claims."""
    tenant_id = get_tenant_id()
    audience = audience_override or get_api_audience()
    if not tenant_id or not audience:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication service misconfigured: TENANT_ID and CLIENT_ID/API_AUDIENCE are required.",
        )

    validator = _get_jwt_validator(tenant_id, audience)
    try:
        core_user = await validator.validate_token(token)
    except IdentityProviderUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to fetch Entra ID signing keys.",
        ) from exc
    except (AuthError, AuthorizationError) as exc:
        raise ValueError("Invalid or expired Entra ID token") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to fetch Entra ID signing keys.",
        ) from exc

    claims = core_user.raw_claims or {}
    if expected_nonce is None:
        required_scope = get_platform_api_scope()
        if browser_auth() is not None:
            if claims.get("tid") != tenant_id or not claims.get("oid") or required_scope not in core_user.scopes:
                raise ValueError("Valid delegated Portal access token required")
        else:
            raw_roles = list(core_user.roles) + list(core_user.app_roles)
            distinct_api_aud = bool(get_api_audience() and get_client_id() and get_api_audience() != get_client_id())
            if claims.get("nonce") or (
                distinct_api_aud
                and claims.get("aud") == get_client_id()
                and required_scope not in core_user.scopes
                and not raw_roles
            ):
                raise ValueError("Valid Portal API access token required (ID tokens are rejected)")

    if expected_nonce is not None:
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
            raise ValueError("Invalid OIDC token nonce")

    groups = list(core_user.groups)
    if not groups and ("groups" in (claims.get("_claim_names") or {}) or bool(claims.get("hasgroups"))):
        try:
            obo = await validator.exchange_obo_token(
                token, ["https://graph.microsoft.com/GroupMember.Read.All"]
            )
            redis_client = get_runtime().redis
            groups = await validator.resolve_group_overage(
                obo["access_token"],
                core_user.oid,
                redis_client=redis_client,
                cache_ttl_seconds=3600,
            )
        except Exception as exc:
            logger.warning("Graph API group overage OBO/fetch failed for OID %s: %s", core_user.oid, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Unable to resolve directory group memberships.",
            ) from exc

    all_roles = list(core_user.roles) + list(core_user.app_roles)
    return AuthenticatedUser(
        oid=core_user.oid,
        email=core_user.email or "unknown@research-org.ca",
        name=core_user.name or core_user.email or "Authenticated User",
        department=_infer_department(groups),
        groups=groups,
        roles=all_roles,
        raw_token=token,
    )


async def validate_token(
    token: str,
    *,
    audience_override: Optional[str] = None,
    expected_nonce: Optional[str] = None,
) -> AuthenticatedUser:
    """Validate a Bearer token via ``platform_core.auth.EntraJWTValidator`` (PyJWT) or dev mock."""
    if token.startswith(session_store.SESSION_PREFIX):
        return _resolve_session_token(token)

    if is_mock_auth_enabled() and token.startswith(demo_handoff.SESSION_PREFIX):
        persona_key = demo_handoff.session_persona(token) if demo_handoff.get_handoff_secret() else None
        if not persona_key:
            raise ValueError("Expired demo session")
        token = f"mock-{persona_key}"

    if is_mock_auth_enabled() and token.startswith("mock-"):
        return _resolve_mock_token(token)

    return await _validate_entra_token(
        token, audience_override=audience_override, expected_nonce=expected_nonce
    )


def _browser_user(record: dict[str, Any]) -> AuthenticatedUser:
    groups = list(record["groups"])
    return AuthenticatedUser(
        oid=record["oid"],
        email=record["email"],
        name=record["name"],
        department=_infer_department(groups),
        groups=groups,
        roles=list(record.get("roles") or []),
        browser_session_id=record["session_id"],
    )


async def try_get_optional_user(
    request: Request,
    authorization: Optional[str] = None,
) -> Optional[AuthenticatedUser]:
    """Resolve the current user if a valid Bearer token or session cookie is present, else ``None``."""
    token: Optional[str] = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    elif browser_auth() is not None:
        record = await browser_session(request)
        return _browser_user(record) if record else None
    elif request.cookies.get("dd_portal_session"):
        token = request.cookies.get("dd_portal_session")
    if not token:
        return None
    try:
        return await validate_token(token)
    except (ValueError, HTTPException):
        return None


async def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_simulate_groups: Optional[str] = Header(default=None),
) -> AuthenticatedUser:
    """FastAPI dependency resolving the authenticated user, CSRF guard, and simulator groups."""
    if not (authorization and authorization.startswith("Bearer ")) and browser_auth() is not None:
        record = await browser_session(request, require_csrf=True)
        if not record:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
        user = _browser_user(record)
        if x_simulate_groups is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Group simulation is unavailable for Entra browser sessions.",
            )
        return user

    token: Optional[str] = None
    used_cookie = False
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    elif request.cookies.get("dd_portal_session"):
        token = request.cookies.get("dd_portal_session")
        used_cookie = True

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if used_cookie and request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        csrf_cookie = request.cookies.get("dd_csrf_token", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        rec = session_store.get_session(token) if token.startswith(session_store.SESSION_PREFIX) else None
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

    try:
        user = await validate_token(token)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if x_simulate_groups is not None:
        if not user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can simulate Entra group memberships.",
            )
        sim_groups = [g.strip() for g in x_simulate_groups.split(",") if g.strip()]
        user.simulated_groups = sim_groups

    return user


async def require_admin(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> AuthenticatedUser:
    """FastAPI dependency requiring an authenticated administrator (ignores ``X-Simulate-Groups``)."""
    user = await get_current_user(request=request, authorization=authorization, x_simulate_groups=None)
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator role required for this operation.",
        )
    return user


def require_admin_role(*allowed_roles: str):
    """Return a FastAPI dependency requiring any of ``allowed_roles`` (or ``admin`` superset)."""
    allowed = set(allowed_roles) | {"admin"}

    async def _require_scoped_admin(
        request: Request,
        authorization: Optional[str] = Header(default=None),
    ) -> AuthenticatedUser:
        user = await get_current_user(request=request, authorization=authorization, x_simulate_groups=None)
        if not (set(user.effective_roles) & allowed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient administrative role for this operation.",
            )
        return user

    return _require_scoped_admin


__all__ = [
    "ALL_ADMIN_ROLES",
    "AuthError",
    "AuthenticatedUser",
    "AuthorizationError",
    "MOCK_PERSONAS",
    "MOCK_ROLE_TOKENS",
    "PLATFORM_MOCK_PERSONAS",
    "ROLES",
    "browser_auth",
    "browser_session",
    "check_user_roles",
    "get_current_user",
    "get_mock_personas",
    "list_mock_personas",
    "require_admin",
    "require_admin_role",
    "sanitize_return_to",
    "try_get_optional_user",
    "validate_token",
]

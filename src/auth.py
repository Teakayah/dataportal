"""Entra ID JWT authentication, development mock personas, and admin access simulator."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

import httpx
from fastapi import Header, HTTPException, Request, status
from jose import JWTError, jwt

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
from src.models import MockPersona, UserProfile
from src.platform_auth import browser_auth, browser_session
from src.services import demo_handoff, session_store

logger = logging.getLogger(__name__)

# Cache Entra ID JWKS and Graph group overage lookups for 1 hour to minimize external calls.
_JWKS_TTL = 3600.0
_JWKS_REFRESH_MIN_INTERVAL = 30.0
_jwks_cache: dict = {}
_jwks_fetched_at: float = 0.0
_jwks_last_forced_refresh: float = 0.0
_jwks_lock = asyncio.Lock()
_graph_groups_cache: dict[str, tuple[float, list[str]]] = {}

ALL_ADMIN_ROLES = frozenset(
    {
        "operations_viewer",
        "service_operator",
        "brand_administrator",
        "access_approver",
        "admin",
    }
)

MOCK_ROLE_TOKENS: dict[str, dict] = {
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


MOCK_PERSONAS: dict[str, dict] = {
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


def get_mock_personas() -> dict[str, dict]:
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


async def _get_jwks(tenant_id: str, force_refresh: bool = False) -> dict:
    """Fetch and cache the Entra ID v2.0 JSON Web Key Set (JWKS) for ``tenant_id``.

    When ``force_refresh`` is True (e.g., on an unseen ``kid``), refreshes the cache
    at most once every ``_JWKS_REFRESH_MIN_INTERVAL`` seconds under ``_jwks_lock``.

    Raises:
        httpx.HTTPStatusError: If Microsoft's JWKS discovery endpoint returns an error.
    """
    global _jwks_cache, _jwks_fetched_at, _jwks_last_forced_refresh
    async with _jwks_lock:
        now = time.monotonic()
        if not force_refresh and _jwks_cache and (now - _jwks_fetched_at) < _JWKS_TTL:
            return _jwks_cache
        if force_refresh and _jwks_cache and (now - _jwks_last_forced_refresh) < _JWKS_REFRESH_MIN_INTERVAL:
            return _jwks_cache
        jwks_url = f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys"
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(jwks_url)
            resp.raise_for_status()
            _jwks_cache = resp.json()
            _jwks_fetched_at = now
            if force_refresh:
                _jwks_last_forced_refresh = now
        return _jwks_cache


async def _fetch_groups_graph(access_token: str, user_oid: str) -> list[str]:
    """Resolve security group IDs via OAuth2 OBO + Microsoft Graph when JWT has group overage.

    Exchanges the API bearer token for a Microsoft Graph token via On-Behalf-Of (OBO),
    paginates through ``@odata.nextLink`` pages from ``/me/getMemberObjects``, and caches
    successful results per ``user_oid`` for 1 hour. Transient or auth failures are never
    cached and raise HTTP 503 instead of silently dropping user memberships.

    Raises:
        HTTPException: 503 if OBO configuration is missing or OBO/Graph calls fail.
    """
    now = time.monotonic()
    cached = _graph_groups_cache.get(user_oid)
    if cached and (now - cached[0]) < 3600.0:
        return cached[1]

    tenant_id = get_tenant_id()
    client_id = get_client_id()
    client_secret = get_client_secret()
    if not tenant_id or not client_id or not client_secret:
        logger.error("Graph group overage OBO credentials missing for OID %s", user_oid)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to resolve directory group memberships.",
        )

    groups: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            obo_resp = await client.post(
                f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "assertion": access_token,
                    "scope": "https://graph.microsoft.com/GroupMember.Read.All",
                    "requested_token_use": "on_behalf_of",
                },
            )
            obo_resp.raise_for_status()
            obo_payload = obo_resp.json()
            graph_token = obo_payload.get("access_token") if isinstance(obo_payload, dict) else None
            if not graph_token:
                raise ValueError("OBO response missing access_token")

            next_url: Optional[str] = "https://graph.microsoft.com/v1.0/me/getMemberObjects"
            page_count = 0
            while next_url and page_count < 20:
                if not next_url.startswith("https://graph.microsoft.com/"):
                    raise ValueError("Unexpected Graph pagination URL")
                graph_resp = await client.post(
                    next_url,
                    headers={"Authorization": f"Bearer {graph_token}"},
                    json={"securityEnabledOnly": True},
                )
                graph_resp.raise_for_status()
                page_data = graph_resp.json()
                groups.extend(page_data.get("value", []))
                next_url = page_data.get("@odata.nextLink")
                page_count += 1
    except Exception as exc:
        logger.warning("Graph API group overage OBO/fetch failed for OID %s: %s", user_oid, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to resolve directory group memberships.",
        ) from exc

    _graph_groups_cache[user_oid] = (now, groups)
    return groups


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


async def validate_token(
    token: str,
    *,
    audience_override: Optional[str] = None,
    expected_nonce: Optional[str] = None,
) -> AuthenticatedUser:
    """Validate a Bearer token (Entra ID RS256 JWT or development ``mock-<persona>``).

    Args:
        token: Raw token string extracted from Authorization header or session cookie.
        audience_override: Optional expected ``aud`` claim override (used for OIDC ID token checks).
        expected_nonce: Optional OIDC ``nonce`` claim to verify when validating an ID token.

    Returns:
        An :class:`AuthenticatedUser` populated with identity claims and security groups.

    Raises:
        ValueError: If a mock persona is unknown or the Entra ID JWT fails signature,
            audience, or issuer validation.
        HTTPException: 500 if Entra ID mode is active without ``TENANT_ID`` and
            ``CLIENT_ID``/``API_AUDIENCE`` configured.
    """
    # Server-side cryptographic session store lookup (isolated per session ID)
    if token.startswith(session_store.SESSION_PREFIX):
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

    # Security invariant: mock-* tokens are accepted ONLY when is_mock_auth_enabled() is True
    # (ENVIRONMENT=development AND ENABLE_MOCK_AUTH=true).
    if is_mock_auth_enabled() and token.startswith(demo_handoff.SESSION_PREFIX):
        persona_key = demo_handoff.session_persona(token) if demo_handoff.get_handoff_secret() else None
        if not persona_key:
            raise ValueError("Expired demo session")
        token = f"mock-{persona_key}"
    if is_mock_auth_enabled() and token.startswith("mock-"):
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
        if not persona:
            raise ValueError(f"Unknown mock persona: {persona_key}")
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

    tenant_id = get_tenant_id()
    audience = audience_override or get_api_audience()
    if not tenant_id or not audience:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication service misconfigured: TENANT_ID and CLIENT_ID/API_AUDIENCE are required.",
        )

    jwks = await _get_jwks(tenant_id)
    try:
        unverified_header = jwt.get_unverified_header(token)
    except JWTError:
        unverified_header = {}
    kid = unverified_header.get("kid") if isinstance(unverified_header, dict) else None
    keys = jwks.get("keys", []) if isinstance(jwks, dict) else []
    if kid and not any(isinstance(k, dict) and k.get("kid") == kid for k in keys):
        try:
            jwks = await _get_jwks(tenant_id, force_refresh=True)
        except TypeError:
            # Keep compatibility with unit-test stubs accepting only (tenant_id).
            jwks = await _get_jwks(tenant_id)

    issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
    try:
        claims = jwt.decode(
            token,
            jwks,
            algorithms=["RS256"],
            audience=audience,
            issuer=issuer,
            options={"require_exp": True},
        )
    except JWTError as exc:
        raise ValueError("Invalid or expired Entra ID token") from exc

    tid_claim = claims.get("tid")
    if tid_claim is not None and str(tid_claim).strip() != tenant_id:
        raise ValueError("Entra ID token tenant mismatch")
    if browser_auth() is not None and expected_nonce is None:
        scopes = set(str(claims.get("scp") or "").split())
        required_scope = get_platform_api_scope()
        if tid_claim != tenant_id or not claims.get("oid") or required_scope not in scopes:
            raise ValueError("Valid delegated Portal access token required")

    if expected_nonce is not None:
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
            raise ValueError("Invalid OIDC token nonce")

    oid = str(claims.get("oid") or claims.get("sub") or "").strip()
    if not oid:
        raise ValueError("Entra ID token missing required subject claim (oid/sub)")
    email = claims.get("preferred_username") or claims.get("email") or claims.get("upn", "")
    name = claims.get("name") or email or "Authenticated User"
    groups: list[str] = list(claims.get("groups", []))
    raw_roles = claims.get("roles") or []
    if isinstance(raw_roles, str):
        roles = [raw_roles.strip()] if raw_roles.strip() else []
    elif isinstance(raw_roles, list):
        roles = [str(r).strip() for r in raw_roles if str(r).strip()]
    else:
        roles = []
    # Entra ID omits the `groups` array and sets `_claim_names.groups` when a user belongs to >200 groups.
    if not groups and "groups" in claims.get("_claim_names", {}):
        groups = await _fetch_groups_graph(token, oid)

    return AuthenticatedUser(
        oid=oid,
        email=email,
        name=name,
        department=_infer_department(groups),
        groups=groups,
        roles=roles,
        raw_token=token,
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


def _browser_user(record: dict) -> AuthenticatedUser:
    groups = list(record["groups"])
    return AuthenticatedUser(
        oid=record["oid"], email=record["email"], name=record["name"],
        department=_infer_department(groups), groups=groups, roles=list(record["roles"]),
        browser_session_id=record["session_id"],
    )


async def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_simulate_groups: Optional[str] = Header(default=None),
) -> AuthenticatedUser:
    """FastAPI dependency resolving the authenticated user, CSRF guard, and simulator groups.

    Reads the token from ``Authorization: Bearer <token>`` first, falling back to the
    ``dd_portal_session`` HttpOnly cookie. Cookie-authenticated mutating requests
    (POST/PUT/PATCH/DELETE) require a matching ``X-CSRF-Token`` header and ``dd_csrf_token``
    cookie. If ``X-Simulate-Groups`` is provided, enforces that the caller is a real
    administrator before attaching ``simulated_groups``.

    Raises:
        HTTPException: 401 if missing/invalid token; 403 if CSRF fails or a non-admin
            sends ``X-Simulate-Groups``.
    """
    if not (authorization and authorization.startswith("Bearer ")) and browser_auth() is not None:
        record = await browser_session(request, require_csrf=True)
        if not record:
            raise HTTPException(401, "Authentication required")
        user = _browser_user(record)
        if x_simulate_groups is not None:
            raise HTTPException(403, "Group simulation is unavailable for Entra browser sessions.")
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
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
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

    # Security invariant: only real administrators may override effective_groups via X-Simulate-Groups.
    sim_raw = x_simulate_groups
    if sim_raw is not None:
        if not user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can simulate Entra group memberships.",
            )
        sim_groups = [g.strip() for g in sim_raw.split(",") if g.strip()]
        user.simulated_groups = sim_groups

    return user


async def require_admin(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> AuthenticatedUser:
    """FastAPI dependency requiring an authenticated administrator.

    Explicitly clears ``x_simulate_groups`` so admin endpoints evaluate the caller's
    real group memberships and are never simulated down or bypassed.

    Raises:
        HTTPException: 401 if unauthenticated; 403 if the user is not in ``ADMIN_GROUPS``.
    """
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

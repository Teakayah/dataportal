# ADR-002: Entra ID JWT Validation, Graph Group Overage & Admin Simulator Defense-in-Depth

- **Status:** Accepted
- **Date:** 2026-11-15
- **Components:** `src/auth.py`, `src/config.py`, `src/routers/auth_router.py`, `src/routers/admin.py`, `src/services/dd_client.py`

## Context

Enterprise users authenticate via Microsoft Entra ID, and group memberships drive every Power BI and Unity Catalog access decision. In large organizations, users belonging to more than 200 Entra groups receive a `_claim_names.groups` overage indicator instead of an inline `groups` array in their JWT. At the same time, portal administrators need a live "Role Preview" simulator in the UI to verify what a specific department or custom group set can see without needing separate test accounts, while developers need fast local personas without live Entra ID credentials.

## Decision

1. **OIDC BFF + RS256 JWT + JWKS Caching**: `GET /api/v1/auth/login` initiates Entra ID PKCE Authorization Code sign-in with an HMAC-signed `dd_oidc_state` cookie, and `GET /api/v1/auth/callback` exchanges the code, validates tokens, and sets `dd_portal_session` (`HttpOnly`, `SameSite=Lax`, `Secure` in production) plus `dd_csrf_token` (enforced via `X-CSRF-Token` on cookie-authenticated mutations; `SignInView.tsx` navigates to `/api/v1/auth/login` when `mockAuthEnabled` is false). `validate_token` in `src/auth.py` validates Bearer/cookie tokens using `RS256` against `https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys` (cached for 3600s with `asyncio.Lock` rate-limited `kid`-miss refresh), enforcing `audience`, `issuer`, and non-empty `oid`/`sub`.
2. **Microsoft Graph Overage Resolution via OBO**: When `claims.get("groups")` is empty and `"groups"` appears in `claims.get("_claim_names", {})`, `_fetch_groups_graph` exchanges the API token via OAuth2 On-Behalf-Of (`on_behalf_of`) using `CLIENT_ID` and `CLIENT_SECRET`, paginates `https://graph.microsoft.com/v1.0/me/getMemberObjects` (`@odata.nextLink`, `securityEnabledOnly: True`), caches successes per `oid` for 3600 seconds, and raises `HTTP 503` on failure (never caching empty failures).
3. **Strict Development Gating for Mock Auth**: `mock-<persona>` tokens and `/api/v1/auth/personas` + `/api/v1/auth/mock-login` are only enabled when `is_mock_auth_enabled()` is true — requiring **both** `ENABLE_MOCK_AUTH=true` and `ENVIRONMENT=development`. Production deployments (`ENVIRONMENT=production`, `ENABLE_MOCK_AUTH=false` in `Dockerfile` and `k8s/deployment-portal.yaml`) reject mock tokens.
4. **Defense-in-Depth Admin Simulator (`X-Simulate-Groups`)**:
   - `get_current_user` only honors `X-Simulate-Groups` if `user.is_admin` is true; non-admin callers sending `X-Simulate-Groups` receive `HTTP 403`.
   - `require_admin` explicitly calls `get_current_user(..., x_simulate_groups=None)`, ensuring an administrator cannot accidentally or maliciously alter admin privileges during simulation, and admin endpoints always verify true `user.is_admin`.
   - When `user.is_simulating` is true, telemetry writes (`search`, `assistant`, `events`, `access-requests`) are suppressed so simulated browsing never pollutes utilization analytics, and `dd_client` bypasses `dd-api` Bearer forwarding in favor of local push-down evaluation against `user.effective_groups` (because `dd-api` would otherwise evaluate the admin's raw JWT claims).

## Alternatives Considered

- **Allowing `X-Simulate-Groups` in frontend state only**: Would not test actual backend SQL push-down RBAC or catch backend permission bugs.
- **Forwarding `X-Simulate-Groups` to `dd-api`**: Would require `dd-api` to trust simulation headers from `dd-portal` across pod boundaries, widening the trust surface.

## Consequences

- **Positive:** Real backend RBAC verification via the admin simulator, zero analytics pollution during simulation, resilient handling of Entra group overage tokens, and hard fail-closed behavior in production.
- **Negative / Constraints:** While simulating, Data Dictionary table lookups use the local DuckDB catalog/demo store (`_query_local_uc_tables`) rather than remote `dd-api`, so the local `DUCKDB_CATALOG_PATH` (or demo tables) must stay in sync with `dd-api` for simulated table previews to reflect production Unity Catalog state.

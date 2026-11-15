# Authentication, Identity & Push-Down RBAC

Data Portal enforces Microsoft Entra ID group-based authorization end-to-end—from token validation through SQL push-down queries—while providing an administrator-only Role Preview Simulator and development personas.

## Token Resolution & Validation (`src/auth.py`)

```mermaid
flowchart TD
    Req[HTTP Request] --> Extract{Authorization Bearer\nor dd_portal_session cookie?}
    Extract -->|Missing| U401[401 Unauthorized]
    Extract -->|Present| MockCheck{is_mock_auth_enabled AND\ntoken starts with mock-?}
    MockCheck -->|Yes| Persona[Resolve MOCK_PERSONAS]
    MockCheck -->|No| ConfigCheck{TENANT_ID & audience set?}
    ConfigCheck -->|No| E500[500 Misconfigured]
    ConfigCheck -->|Yes| JWKS[Fetch/Cache Entra JWKS\n3600s TTL + kid refresh]
    JWKS --> Decode[Verify RS256, iss, aud, oid/sub]
    Decode -->|JWTError| U401
    Decode -->|Valid| Overage{groups empty AND\n_claim_names.groups?}
    Overage -->|Yes| Graph[OBO Token + Graph /me/getMemberObjects\nnextLink + 3600s TTL, 503 on error]
    Overage -->|No| User[AuthenticatedUser]
    Persona --> CSRFCheck
    Graph --> User --> CSRFCheck{Cookie auth AND\nmutating method?}
    CSRFCheck -->|Mismatch| F403[403 Forbidden]
    CSRFCheck -->|OK / Bearer| SimCheck{X-Simulate-Groups header?}
    SimCheck -->|Absent| Done[Return AuthenticatedUser]
    SimCheck -->|Present & !is_admin| F403
    SimCheck -->|Present & is_admin| SimUser[Set user.simulated_groups]
```

### Key Invariants

1. **Dual-Factor Mock Gate (`is_mock_auth_enabled`)**: Mock tokens (`mock-<persona>`) and `/api/v1/auth/{personas,mock-login}` are enabled **only** when `ENVIRONMENT == "development"` **and** `ENABLE_MOCK_AUTH == "true"`. Unknown personas are rejected with `ValueError` (`401` on `validate_token` / `404` on `/mock-login`).
2. **Entra ID OIDC BFF & JWT Verification**: Production browser sign-in uses `GET /api/v1/auth/login` (PKCE `S256` + HMAC-signed `dd_oidc_state` cookie via `get_state_signing_key()`) and `GET /api/v1/auth/callback`, which validates the `id_token`/`access_token` (`nonce`, `RS256`, `iss`, `aud`) and issues `dd_portal_session` (`HttpOnly`, `SameSite=Lax`, `Secure` in production, bounded `max_age`) plus `dd_csrf_token`. `validate_token` verifies tokens against `https://login.microsoftonline.com/{TENANT_ID}/discovery/v2.0/keys` (cached in `_jwks_cache` for `_JWKS_TTL = 3600.0` seconds with an `asyncio.Lock` rate-limited `kid`-miss refresh), enforcing `issuer`, `audience`, and a non-empty `oid`/`sub` claim.
3. **CSRF Double-Submit Protection (`get_current_user`)**: Mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`) authenticated via the `dd_portal_session` cookie must provide an `X-CSRF-Token` header matching the `dd_csrf_token` cookie (`hmac.compare_digest`); requests presenting an explicit `Authorization: Bearer` header remain exempt from CSRF checks.
4. **Graph Group Overage Resolution via OBO (`_fetch_groups_graph`)**: If Entra omits inline `groups` and sets `_claim_names.groups`, `validate_token` exchanges the caller's token via OAuth2 On-Behalf-Of (`urn:ietf:params:oauth:grant-type:jwt-bearer`, `requested_token_use="on_behalf_of"`, `scope="https://graph.microsoft.com/GroupMember.Read.All"`) using `CLIENT_ID` + `CLIENT_SECRET`, paginates `https://graph.microsoft.com/v1.0/me/getMemberObjects` (`@odata.nextLink`), and caches successful group lists per `user_oid` for 3600 seconds. Failures are **never** cached and raise `HTTP 503` instead of silently dropping memberships.
5. **Role Properties on `AuthenticatedUser`**:
   - `is_admin`: `not get_admin_groups().isdisjoint(self.groups)` (evaluated against real `groups`, never `simulated_groups`).
   - `is_editor`: `self.is_admin or not get_editor_groups().isdisjoint(self.groups)`.
   - `effective_groups`: Returns `self.simulated_groups` if not `None`, else `self.groups`.

## Development Personas (`MOCK_PERSONAS`)

| Persona ID | Label | Department | Groups | Admin? |
| :--- | :--- | :--- | :--- | :--- |
| `finance` | Finance Analyst | Finance | `finance_group`, `all_employees` | No |
| `sales` | Commercial Ops | Sales | `sales_group`, `all_employees` | No |
| `hr` | People Partner | HR | `hr_group`, `all_employees` | No |
| `research` | R&D Scientist | Research | `research_group`, `all_employees` | No |
| `it` | Technology Operations | IT | `it_group`, `all_employees` | No |
| `executive` | Executive Leadership | Executive | `executive_group`, `finance_group`, `sales_group`, `all_employees` | No |
| `admin` | Portal Administrator | Data Stewardship | `admin_group`, `it_group`, `finance_group`, `sales_group`, `hr_group`, `research_group`, `executive_group`, `all_employees` | Yes |

> *Note:* `ADMIN_GROUPS` defaults to `admin_group`, so only callers holding `admin_group` (unless overridden via `ADMIN_GROUPS`) satisfy `is_admin`.

## Admin Role Simulator Defense-in-Depth

1. **Header Gate (`get_current_user`)**: If `X-Simulate-Groups` is present and `not user.is_admin`, FastAPI immediately raises `HTTP 403`.
2. **Admin Route Isolation (`require_admin`)**: Every `/api/v1/admin/*` route depends on `require_admin`, which invokes `get_current_user(..., x_simulate_groups=None)` so simulation headers cannot affect admin authorization or elevate/suppress admin status.
3. **Telemetry Isolation**: When `user.is_simulating` is true, `/api/v1/portal/search`, `/api/v1/portal/assistant`, `/api/v1/portal/events`, and `/api/v1/portal/access-requests` skip writing to `user_data.portal_events`.
4. **Companion `dd-api` Bypass During Simulation**: In `src/services/dd_client.py`, `is_simulating=True` skips forwarding the admin's `bearer_token` to `dd-api` (which would evaluate the admin's real token claims) and evaluates `effective_groups` directly via local DuckDB push-down SQL.

## Push-Down SQL RBAC (`src/db.py` & `src/services/dd_client.py`)

Both Power BI assets and local Unity Catalog tables apply group filtering inside DuckDB SQL:

- **Workspaces (`list_authorized_workspaces`)** & **Dashboards (`list_authorized_dashboards`)**:
  - Build a `user_grants` CTE filtering `user_data.portal_permissions` by `principal IN ({ph}) OR principal = 'SELECT_ALL_USERS'`.
  - Return `(ug.asset_id IS NOT NULL) AS has_access` and `access_status` (`"granted"` vs `"discoverable"`).
  - Restrict returned rows in `WHERE`:
    ```sql
    WHERE (ug.asset_id IS NOT NULL)
       OR (? = TRUE AND w.is_discoverable = TRUE)
    ```
  - When `include_discoverable` is `False`, only granted assets are returned. When `True`, restricted assets with `is_discoverable = TRUE` are visible for access requests with sensitive fields (`workspace_url`, `pbi_workspace_guid`, `embed_or_deep_url`, `pbi_report_guid`, `linked_tables`, `required_groups`) scrubbed, while non-discoverable restricted assets (e.g., `ws-platform-finops` / `db-databricks-finops` with `is_discoverable = FALSE`) remain strictly hidden from listing endpoints and are rejected (`404`) by `create_access_request` (`POST /api/v1/portal/access-requests`).
- **Empty Group Guard (`_group_placeholders`)**: If `effective_groups` is empty (e.g., simulating `""`), `_group_placeholders` substitutes `["__no_group_match__"]` so SQL `IN (?)` remains valid and matches only `SELECT_ALL_USERS`.
- **Unity Catalog Tables (`_query_local_uc_tables`, `get_table_detail`)**: Join `tables_metadata` with `permissions_cache` (or `user_data.demo_uc_tables` with `user_data.demo_uc_permissions`) using the same `principal IN ({ph}) OR principal = 'SELECT_ALL_USERS'` predicate. Unauthorized `inspect_table` calls return `404`.

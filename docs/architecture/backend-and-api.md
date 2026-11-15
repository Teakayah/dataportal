# Backend & API Architecture

The backend is a **FastAPI** application (`src/main.py`) exposing health probes, authentication/persona endpoints, user-facing portal endpoints, admin catalog/analytics endpoints, and static SPA serving.

## Application Entry Point & Middleware (`src/main.py`)

- **Lifespan (`lifespan`)**: Calls `get_connection()` on startup so DuckDB schemas (`user_data.*`) and initial seed data are initialized before serving traffic.
- **Security Headers (`SecurityHeadersMiddleware`)**: Pure ASGI middleware injecting headers on every `http.response.start`:
  - `x-content-type-options: nosniff`
  - `x-frame-options: DENY`
  - `referrer-policy: strict-origin-when-cross-origin`
  - `x-xss-protection: 0`
  - `content-security-policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: https:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`
  - `permissions-policy: geolocation=(), microphone=(), camera=()`
  - `strict-transport-security: max-age=31536000; includeSubDomains` (evaluated dynamically on each response when `get_environment() == "production"`)
- **CORS (`CORSMiddleware`)**: Configured with `get_allowed_origins()` (`"*"` stripped), `allow_credentials=bool(_allowed_origins) and "*" not in _allowed_origins`, methods `GET, POST, PUT, DELETE, OPTIONS`, and allowed headers `Authorization, Content-Type, Accept, X-Simulate-Groups, X-CSRF-Token`.
- **Static & SPA Fallback**:
  - `GET /colors_and_type.css`: Serves from `frontend/dist/colors_and_type.css` or `frontend/public/colors_and_type.css`.
  - `/assets`: Mounted via `StaticFiles` when `frontend/dist/assets` exists.
  - `GET /{full_path:path}` (`spa_fallback`): Returns `404` JSON for exact `"api"` / `"health"` or unmatched `api/*` / `health/*` paths; serves static files inside `FRONTEND_DIST` or `FRONTEND_PUBLIC` verified via `candidate.is_relative_to(resolved_base)`; falls back to `frontend/dist/index.html`.

## Configuration (`src/config.py`)

All runtime settings are read dynamically via getter functions from environment variables (facilitating test overrides via `monkeypatch.setenv`), anchored on `BASE_DIR = Path(__file__).resolve().parent.parent`:

| Function | Env Var(s) | Default / Fallback |
| :--- | :--- | :--- |
| `get_environment()` | `ENVIRONMENT` | `"development"` (lowercased) |
| `is_mock_auth_enabled()` | `ENABLE_MOCK_AUTH`, `ENVIRONMENT` | `True` only if `ENABLE_MOCK_AUTH=true` **and** `ENVIRONMENT=development` |
| `is_demo_mode()` | `DEMO_DATA` | `True` (`"true"`) |
| `get_tenant_id()` | `TENANT_ID` | `""` |
| `get_client_id()` | `CLIENT_ID` | `""` |
| `get_client_secret()` | `CLIENT_SECRET` | `""` |
| `get_api_audience()` | `API_AUDIENCE`, `CLIENT_ID` | `API_AUDIENCE` or falls back to `get_client_id()` |
| `get_redirect_uri()` | `REDIRECT_URI` | `"http://localhost:8000/api/v1/auth/callback"` |
| `get_admin_groups()` | `ADMIN_GROUPS` | `frozenset({"admin_group"})` |
| `get_editor_groups()` | `EDITOR_GROUPS` | `frozenset({"editor_group", "finance_group", "admin_group"})` |
| `get_duckdb_catalog_path()` | `DUCKDB_CATALOG_PATH` | `<BASE_DIR>/data/dict.duckdb` |
| `get_user_data_path()` | `USER_DATA_PATH` | `<BASE_DIR>/data/portal_user_data.duckdb` |
| `get_dd_app_url()` | `DD_APP_URL` | `"http://localhost:8501"` (trailing `/` stripped) |
| `get_dd_api_url()` | `DD_API_URL` | `""` (trailing `/` stripped) |
| `get_allowed_origins()` | `ALLOWED_ORIGINS` | Development localhost origins (`8000`/`5173`) in `development`, `[]` otherwise (`"*"` stripped) |
| `get_pbi_credentials()` | `PBI_TENANT_ID`, `PBI_CLIENT_ID`, `PBI_CLIENT_SECRET` | `("", "", "")` |
| `get_assistant_llm_endpoint()` | `ASSISTANT_LLM_ENDPOINT`, `ASSISTANT_LLM_API_KEY` | `("", "")` |

Also exposes `get_state_signing_key()` (deriving an HMAC-SHA256 key from `CLIENT_SECRET` or an ephemeral process secret in dev) for signing OIDC state cookies.

## API Route Catalog

### Health (`src/routers/health.py`, prefix `/health`)

| Method | Path | Auth | Handler | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health/live` | None | `liveness` | Kubernetes liveness probe (`{"status": "alive"}`). |
| `GET` | `/health/ready` | None | `readiness` | Executes `SELECT 1` on DuckDB; logs exceptions server-side and returns generic `503` (`"Service not ready"`) if unavailable. |

### Authentication (`src/routers/auth_router.py`, prefix `/api/v1/auth`)

| Method | Path | Auth | Handler | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/auth/config` | None | `auth_config` | Returns `environment`, `mock_auth_enabled`, `oidc_enabled`, and `authenticated`. |
| `GET` | `/api/v1/auth/login` | None | `login` | Initiates Entra ID OIDC Authorization Code + PKCE flow with HMAC-signed `dd_oidc_state` cookie (`503` if unconfigured). |
| `GET` | `/api/v1/auth/callback` | None | `auth_callback` | Verifies `dd_oidc_state` & `nonce`, exchanges code with PKCE + `CLIENT_SECRET`, sets `dd_portal_session` (`HttpOnly`, `SameSite=Lax`, `Secure` in prod) + `dd_csrf_token`, redirects to `/`. |
| `GET` | `/api/v1/auth/personas` | None (dev only) | `get_personas` | Lists `MOCK_PERSONAS`; returns `404` when mock auth disabled. |
| `POST` | `/api/v1/auth/mock-login` | None (dev only) | `mock_login` | Validates `MockLoginRequest.persona`, sets `HttpOnly` `dd_portal_session` + `dd_csrf_token` cookies, returns Bearer token & `UserProfile`. |
| `POST` | `/api/v1/auth/logout` | None | `logout` | Deletes `dd_portal_session` and `dd_csrf_token` cookies. |
| `GET` | `/api/v1/auth/me` | `get_current_user` | `get_me` | Returns current `UserProfile` (including active simulation state). |

### Portal (`src/routers/portal.py`, prefix `/api/v1/portal`)

All endpoints depend on `get_current_user` (enforcing `X-CSRF-Token` == `dd_csrf_token` on cookie-authenticated `POST`/`PUT`/`PATCH`/`DELETE` requests).

| Method | Path | Handler | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/portal/bootstrap` | `bootstrap` | Aggregated initial payload (`BootstrapResponse`): user, `dd_app_url`, authorized workspaces, dashboards, UC tables, announcements, pins, recents, user's access requests, summary stats, `available_groups` (admin-only; `[]` for non-admins). Accepts `include_discoverable`. |
| `GET` | `/api/v1/portal/workspaces` | `get_workspaces` | Lists authorized (and optionally discoverable, with sensitive URLs/GUIDs scrubbed when `has_access=False`) workspaces. |
| `GET` | `/api/v1/portal/dashboards` | `get_dashboards` | Lists authorized (and optionally discoverable, with sensitive URLs/GUIDs/`linked_tables`/`required_groups` scrubbed when `has_access=False`) dashboards, filterable by `workspace_id`. |
| `GET` | `/api/v1/portal/search` | `unified_search` | Searches workspaces, dashboards (name, description, domain, tags, `linked_tables`), and UC tables (`dd_client.search_tables`). Records `search` telemetry event unless simulating. |
| `GET` | `/api/v1/portal/tables/{catalog}/{schema}/{table}` | `inspect_table` | Validates identifier segments (`^[A-Za-z0-9_.-]+$`) and returns `DictionaryTableDetail` (columns, description, steward, DQ score, URL-escaped `dd_app_link`) or `404` if unauthorized/missing. |
| `POST` | `/api/v1/portal/assistant` | `guided_assistant` | Runs `answer_where_to_find` (`kpi_dashboard`, `table_definition`, `lineage_trace`, `access_help`; `domain` `max_length=100`) with synonym expansion and guarded `ASSISTANT_LLM_ENDPOINT` enrichment. Logs `assistant_query` event unless simulating. |
| `POST` | `/api/v1/portal/preferences` | `save_preference` | Validates target `asset_id` exists and is accessible/discoverable, then upserts `pin` or `recent` preference. |
| `DELETE` | `/api/v1/portal/preferences` | `remove_preference` | Deletes a user preference entry. |
| `POST` | `/api/v1/portal/events` | `log_event` | Validates target `asset_id` for asset events, records telemetry (`page_view`, `dashboard_open`, `workspace_open`, `dictionary_handoff`, `search`, `assistant_query`, `access_request`), and updates `recent` preferences. Returns `ignored_during_simulation` if simulating. |
| `POST` | `/api/v1/portal/access-requests` | `submit_access_request` | Creates a `pending` access request for a discoverable (or already granted) workspace/dashboard (`201 Created`; `404` if missing or non-discoverable). Logs `access_request` event unless simulating. |
| `GET` | `/api/v1/portal/access-requests/mine` | `my_access_requests` | Lists access requests submitted by `user.oid`. |

### Admin (`src/routers/admin.py`, prefix `/api/v1/admin`)

All endpoints enforce `require_admin` (non-admins receive `403`; simulation headers are ignored; `WorkspaceUpsert` and `DashboardUpsert` validate URLs with `validate_http_url` allowing only `http://` / `https://`).

| Method | Path | Handler | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/admin/analytics` | `admin_analytics` | Returns 1–365 day utilization insights (`get_utilization_insights`). |
| `GET` | `/api/v1/admin/analytics/export.csv` | `export_analytics_csv` | Streams formula-sanitized `portal_utilization.csv` via `export_events_csv`. |
| `POST` | `/api/v1/admin/sync-utilization` | `sync_utilization_to_databricks` | Snapshots 30-day insights into `user_data.pending_sync`. |
| `POST` | `/api/v1/admin/pbi-sync` | `trigger_pbi_sync` | Runs `run_powerbi_sync(admin.email)`. |
| `POST` | `/api/v1/admin/workspaces` | `create_workspace` | Creates a workspace and its `portal_permissions` (`201 Created`). |
| `PUT` | `/api/v1/admin/workspaces/{workspace_id}` | `update_workspace` | Updates an existing workspace and replaces its permission rows. |
| `DELETE` | `/api/v1/admin/workspaces/{workspace_id}` | `remove_workspace` | Cascades deletion to dashboards and permissions; `404` if missing. |
| `POST` | `/api/v1/admin/dashboards` | `create_dashboard` | Creates a dashboard (`201 Created`); `400` if `workspace_id` missing. |
| `PUT` | `/api/v1/admin/dashboards/{dashboard_id}` | `update_dashboard` | Updates a dashboard (`400` on invalid workspace). |
| `DELETE` | `/api/v1/admin/dashboards/{dashboard_id}` | `remove_dashboard` | Deletes a dashboard and its permissions; `404` if missing. |
| `GET` | `/api/v1/admin/announcements` | `list_all_announcements` | Lists active announcements across `list_all_known_groups()`. |
| `POST` | `/api/v1/admin/announcements` | `add_announcement` | Publishes a catalog notice (`notice`, `release`, `maintenance`). |
| `DELETE` | `/api/v1/admin/announcements/{announcement_id}` | `remove_announcement` | Deletes an announcement; `404` if missing. |
| `GET` | `/api/v1/admin/access-requests` | `get_all_access_requests` | Lists all user access requests newest-first. |
| `PUT` | `/api/v1/admin/access-requests/{request_id}` | `update_access_request` | Approves or rejects a request; on `approved` + `grant_group`, inserts a `VIEW` grant into `user_data.portal_permissions`. |

## Guided Support Assistant (`src/services/assistant.py`)

`answer_where_to_find` provides deterministic, RBAC-aware recommendations with optional LLM summary phrasing:

1. **Tokenization & Synonym Expansion (`_tokenize`)**: Extracts lowercase alphanumeric/underscore tokens (`[a-z0-9_]+`) and expands business synonyms from `_SYNONYMS` (e.g., `revenue` -> `ltv`, `mrr`, `orders`, `sales`, `margin`, `budget`; `margin` -> `p&l`, `ebitda`, `budget`, `variance`, `finance`; `salary` -> `compensation`, `bands`, `hr`, `pay`, `headcount`; `cost` -> `dbu`, `finops`, `cluster`, `budget`, `spend`).
2. **Scoring (`_score_text`)**: Scores authorized + discoverable dashboards (`+4` per matching token, `+3` for domain match, `+2` if `has_access`) and authorized Unity Catalog tables (`+4` per matching token, `+3` for domain match), keeping the top 4 of each.
3. **Steward Aggregation**: Collects up to 3 `(steward_email, domain)` entries with associated asset names.
4. **Intent-Specific Guidance**: Generates `summary` and `recommended_action` tailored to `kpi_dashboard`, `table_definition`, `lineage_trace`, or `access_help`.
5. **Optional LLM Enrichment**: If `ASSISTANT_LLM_ENDPOINT` is configured, sends a `POST` request (4.0s timeout, optional `Bearer` key `ASSISTANT_LLM_API_KEY`) with the question and candidate asset names; if the JSON payload is a `dict` containing a non-empty `summary` string, it replaces the lead copy (truncated cleanly to `_MAX_LLM_SUMMARY_CHARS`) and sets `used_llm = True`.

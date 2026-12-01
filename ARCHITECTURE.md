# Architecture — Data Portal

Data Portal serves as the editorial front door (`/`) in front of the companion `datadictionnary` suite (`/dictionary` for the Streamlit UI on `dd-service`, and `/mcp` and `/api/v1/*` on `dd-api-service`), connecting governed **Power BI** workspaces and dashboards with **Unity Catalog** business definitions.

## System Context & Deployment Topology

```mermaid
graph TD
    User[Business User / Browser] -->|HTTPS| Ingress[dd-portal-ingress\nnginx + cert-manager TLS]
    Ingress -->|/| Portal[dd-portal :8000\nFastAPI + React SPA]
    Ingress -->|/dictionary| DDApp[dd-service :8501\nData Dictionary Streamlit UI]
    Ingress -->|/mcp| DDAPI[dd-api-service :8080\nData Dictionary FastAPI]

    Portal -->|JWKS + Graph overage| Entra[Microsoft Entra ID]
    Portal -->|SQL push-down RBAC| PortalDB[(portal_user_data.duckdb\nuser_data.*)]
    Portal -->|Tier 1 HTTP Bearer| DDAPI
    Portal -->|Tier 2 RO DuckDB| DictDB[(dict.duckdb\ntables_metadata + permissions_cache)]
    Portal -->|Optional Client Credentials| PBI[Power BI REST API]
    Portal -->|Optional HTTP POST| LLM[Assistant LLM Endpoint]
    Portal -->|pending_sync outbox| SyncWorker[dd-sync-worker -> Databricks]
```

## Core Architectural Pillars

### 1. Authentication, Session Isolation, Graph Overage & Scoped Admin RBAC (`src/auth.py`, `src/routers/auth_router.py`, `src/services/session_store.py`)
- **Production Entra ID OIDC BFF & Session Isolation**: `GET /api/v1/auth/login` initiates PKCE Authorization Code flow with a single-use HMAC-signed `dd_oidc_state` cookie (preserving sanitized relative `return_to` paths), and `GET /api/v1/auth/callback` exchanges the code, validates RS256 `id_token` (with `nonce`) and `access_token` (`iss`, `aud`, `tid`, `exp`, matching `oid`/`sub`), and stores user claims + delegated `raw_token` in a server-side cryptographic session store (`sid-...`) referenced by the `HttpOnly` `dd_portal_session` cookie. `POST /api/v1/auth/logout` revokes the server-side session and returns an RP-initiated Entra `logout_url`.
- **CSRF Protection**: Cookie-authenticated mutating requests (`POST`/`PUT`/`PATCH`/`DELETE`) must supply an `X-CSRF-Token` header matching the `dd_csrf_token` cookie; explicit `Authorization: Bearer` requests are exempt. The frontend stores no tokens in `localStorage`.
- **Scoped Admin API & Audit**: `require_admin_role()` enforces least-privilege roles (`operations_viewer`, `service_operator`, `brand_administrator`, `access_approver`, plus `admin` superset) from Entra `roles` claims, `ADMIN_GROUPS`, or dev sentinel tokens (`mock-ops-viewer`, `mock-service-operator`, `mock-brand-admin`, `mock-access-approver`). All `/api/v1/admin/*` routes echo `X-Correlation-ID`, enforce `X-Target-Environment` (`409` on mismatch), persist audit events in `user_data.admin_audit_log`, and support `Idempotency-Key` deduplication (`user_data.admin_idempotency`).
- **Graph Overage Resolution**: When Entra omits inline `groups` and sets `_claim_names.groups`, `_fetch_groups_graph` performs an OAuth2 On-Behalf-Of (`on_behalf_of`) exchange with `CLIENT_ID`/`CLIENT_SECRET`, paginates `https://graph.microsoft.com/v1.0/me/getMemberObjects` (`@odata.nextLink`), caches successes per `oid` for 3600s, and raises `HTTP 503` on failure (never caching empty groups).
- **Development Mock Personas**: `mock-<persona>` tokens and `/api/v1/auth/{personas,mock-login,demo-handoff*}` are gated on **both** `ENVIRONMENT=development` and `ENABLE_MOCK_AUTH=true`.
- **Admin Role Simulator**: `X-Simulate-Groups` is honored only for `user.is_admin` (non-admins receive `HTTP 403`). Admin routes use `require_admin` / `require_admin_role` (which ignore `X-Simulate-Groups`), simulated requests suppress telemetry writes, and `dd_client` evaluates simulated groups locally rather than forwarding the admin's raw JWT to `dd-api`.

### 2. SQL Push-Down RBAC (`src/db.py`, `src/services/dd_client.py`)
- `list_authorized_workspaces` and `list_authorized_dashboards` filter assets inside DuckDB via `JOIN` against `user_data.portal_permissions` (`principal IN (...) OR principal = 'SELECT_ALL_USERS'`).
- When `include_discoverable=true`, assets with `is_discoverable = TRUE` are returned with `has_access=False`, `access_status="discoverable"`, and sensitive fields (`workspace_url`, `pbi_workspace_guid`, `embed_or_deep_url`, `pbi_report_guid`, `linked_tables`, `required_groups`) scrubbed; non-discoverable restricted assets remain strictly hidden, and `create_access_request` rejects requests for non-discoverable unauthorized assets (`404`).
- Companion Unity Catalog queries apply the identical `principal IN (...) OR principal = 'SELECT_ALL_USERS'` push-down check against `dd-api`, shared read-only `dict.duckdb` (`tables_metadata` + `permissions_cache`), or `user_data.demo_uc_*`.

### 3. Hybrid Catalog & Three-Tier Integration (`src/services/pbi_sync.py`, `src/services/dd_client.py`)
- **Power BI Hybrid Sync**: `run_powerbi_sync` pulls live Power BI workspaces/reports via `client_credentials` when `PBI_*` env vars are configured while preserving curated `steward_email`, `domain`, `linked_tables`, `portal_permissions`, `is_featured`, and `is_discoverable`; otherwise runs `curated_hybrid_reconciliation` and writes a `pbi_sync_audit` row to `user_data.pending_sync`.
- **Data Dictionary Three-Tier Fallback**: `dd_client` queries `dd-api` HTTP first, falls back to read-only `DUCKDB_CATALOG_PATH` (`tables_metadata`), and finally to seeded `user_data.demo_uc_tables` / `demo_uc_columns` / `demo_uc_permissions`.

### 4. Telemetry & Databricks Outbox (`src/services/analytics.py`)
- `record_event` captures searches (including zero-result queries), asset opens, dictionary handoffs, assistant queries, and access requests in `user_data.portal_events`.
- `get_utilization_insights` aggregates DAU/WAU/MAU, department activity, top assets, zero-result search gaps, and 14-day daily trends.
- `enqueue_databricks_utilization_sync` queues JSON snapshots into `user_data.pending_sync` for asynchronous write-back to `data_governance.dictionary_cache.portal_utilization_events`, alongside direct CSV export (`GET /api/v1/admin/analytics/export.csv`).

### 5. Frontend SPA, Versioned Branding & Editorial Design System (`frontend/`, `locale/`, `src/services/branding.py`)
- React 18 + TypeScript single-page application served from FastAPI (`frontend/dist/`), styled with shared editorial light & dark WCAG 2.1 AA tokens (`colors_and_type.css` + `portal.css`), canonical `locale/{en,fr}.json` compiled into `frontend/src/generated_messages.ts` by `scripts/build_frontend.mjs`, `System`/`Light`/`Dark` theme switcher (`user_data.user_settings`), and versioned company branding (`GET /api/v1/brand/active`, magic-byte-verified logo uploads, WCAG contrast checks).

## Repository Map

| Path | Role |
| :--- | :--- |
| `src/main.py` | FastAPI app initialization, lifespan, `SecurityHeadersMiddleware` (with `X-Correlation-ID`), CORS, static & SPA fallback. |
| `src/config.py` | Dynamic environment variable getters and defaults. |
| `src/auth.py` | Entra ID JWT validation, Graph overage, `MOCK_PERSONAS`, `MOCK_ROLE_TOKENS`, `get_current_user`, `require_admin`, `require_admin_role`. |
| `src/db.py` | Thread-safe DuckDB connection manager, `user_data.*` DDL/seeding, push-down RBAC, catalog CRUD, branding & audit tables. |
| `src/models.py` | Pydantic v2 request/response schemas. |
| `src/routers/` | `health.py`, `auth_router.py`, `brand.py`, `portal.py`, `admin.py`. |
| `src/services/` | `dd_client.py`, `pbi_sync.py`, `assistant.py`, `analytics.py`, `branding.py`, `admin_audit.py`, `session_store.py`, `demo_handoff.py`. |
| `frontend/` | React/TypeScript SPA (`src/`), design tokens & static assets (`public/`), build output (`dist/`). |
| `locale/` | Bilingual `en.json` and `fr.json` translation dictionaries. |
| `scripts/build_frontend.mjs` | Vite wrapper + zero-dependency offline TSX transpiler and lightweight React DOM runtime. |
| `scripts/configure_env.py` | Environment configuration renderer and validator producing `.env`, rendered `k8s/*.yaml`, and optional non-secret `ConfigMap`. |
| `portal.config.example.yaml` | Single-file environment integration template rendered into `.env` and `rendered-k8s/` by `scripts/configure_env.py`. |
| `k8s/` | Production Kubernetes manifests (single-replica `Deployment` `Recreate`, `Service`, split `Ingress`, `NetworkPolicy`, capped `HPA`, `PDB`). |
| `values.yaml` & `charts/data-portal/` | Top-level Helm values and Helm v2 chart mirroring the hardened Kubernetes topology (`Deployment`, `Service`, split `Ingress`, `NetworkPolicy`, `HPA`, `PDB`, optional `ConfigMap`/`Secret`/`PVC`). |
| `.github/workflows/` | GitHub Actions `ci.yml` (tests, Playwright/`axe-core` WCAG, performance, i18n/docs, security/K8s scans) and `cd.yml` (GHCR, Trivy, `kubeconform`, deploy). |
| `tests/` | Pytest API, RBAC, security, deployment/config, accessibility/`axe-core`, `@pytest.mark.performance`, and Playwright UI E2E suites. |

## Detailed Architecture Documentation

- [Backend & API Architecture](docs/architecture/backend-and-api.md)
- [Authentication, Identity & Push-Down RBAC](docs/architecture/auth-and-rbac.md)
- [Data Storage, Catalog Sync & Databricks Outbox](docs/architecture/data-storage-and-sync.md)
- [Frontend SPA, Build Pipeline & i18n](docs/architecture/frontend-and-i18n.md)
- [Kubernetes & Security Topology](docs/architecture/kubernetes-and-security.md)
- [Accessibility Guide (WCAG 2.1 AA)](docs/accessibility.md)
- [Architecture Decision Records (ADRs)](docs/decisions/README.md) ([ADR-007](docs/decisions/ADR-007-production-entra-sso-and-oidc-gateway.md), [ADR-008](docs/decisions/ADR-008-company-branding-and-admin-api.md))

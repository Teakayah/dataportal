# Data Portal Architecture

## 1. High-Level Components

Data Portal is split into three runtime processes sharing **Redis (TLS + Auth + AOF)** and a **Read-Only DuckDB Snapshot**:

1. **Streamlit Portal UI (`app.py`, `src/ui/**`)**:
   - Powered by `platform-ui` (`tokens`, `theme`, `i18n`, `chrome`).
   - Serves the editorial Sign-In view, Overview, Dashboards & Workspaces, Unified Search, Guided Helper, Admin Role Simulator, and Stewardship Admin (Insights, Catalog & Requests, Branding Studio).
   - Theme preferences persist per user via `platform_core.preferences.ThemePreferenceStore`.
2. **Stateless Portal API (`src/main.py`, `src/routers/**`)**:
   - Exposes `/api/v1/brand/*`, `/api/v1/admin/*`, `/api/v1/portal/*`, `/api/v1/auth/*`, and `/health/*` for Data Dictionary, Admin Console, and OIDC BFF flows.
   - Uses `platform_core.middleware` (`SecurityHeadersMiddleware`, `CorrelationIDMiddleware`, `build_cors_origins`) and `platform_core.admin` (`validate_target_environment`, `IdempotencyGuard`, `AdminAuditStore`, `ServiceStatus`).
3. **Singleton Sync Worker (`src/sync_worker.py`)**:
   - Wraps `platform_core.sync_worker.PlatformSyncWorker` (`replicas: 1`).
   - Drains `stream:pending_sync` via consumer group to `DatabricksSQLWarehouseSink` (or `InMemoryWarehouseSink` in dev/test), sends unrecoverable operations to `stream:pending_sync:dlq`, and atomically rebuilds the generation-tagged RO DuckDB snapshot (`rebuild_ro_snapshot`).

## 2. Authentication & RBAC (`src/auth.py`, `src/platform_auth.py`)

- **Production / Staging**:
  - JWT bearer tokens verified with `PyJWT[crypto]` via `platform_core.auth.EntraJWTValidator` (RS256 JWKS with lock-guarded refresh, `iss`/`aud`/`exp`/`tid` validation, OBO exchange, and SSRF-safe `https://graph.microsoft.com/` group overage resolution cached in Redis).
  - Browser OIDC flows use `platform_core.auth.RedisMSALSessionManager` and `platform_core.browser_auth.BrowserAuth` with per-session Redis-isolated `msal.SerializableTokenCache`, `__Host-` HttpOnly cookies, and `sanitize_return_to`.
- **Development Mock Mode**:
  - Strictly gated on `ENVIRONMENT=development` AND `ENABLE_MOCK_AUTH=true`.
- **Scoped Admin RBAC**:
  - Enforces `operations_viewer`, `service_operator`, `brand_administrator`, `access_approver`, and `admin` superset across both FastAPI endpoints and Stewardship UI tabs.

## 3. Storage & Write-Behind Outbox (`src/db.py`)

All durable Portal tables (`portal_workspaces`, `portal_dashboards`, `portal_permissions`, `portal_announcements`, `portal_preferences`, `access_requests`, `brand_profiles`, `brand_logos`, `user_settings`, `portal_events`, `admin_audit_log`, `ui_theme_preferences`, `portal_utilization_snapshots`) use `platform_core.outbox.WriteBehindStore` + `platform_core.db.ReadOnlyDuckDBManager`:
- Web/API replicas never open DuckDB in read-write mode.
- Writes atomically update Redis overlay hashes, append to `stream:pending_sync`, and increment `cache_epoch`.
- Reads merge RO DuckDB snapshot rows with Redis overlays and automatically swap snapshots if `SnapshotOutOfDate` is raised.

## 4. Directory Layout

```text
app.py                     # Streamlit UI entrypoint
src/
  main.py                  # Stateless FastAPI entrypoint
  config.py                # platform_core.config accessors
  auth.py                  # EntraJWTValidator, RBAC, dev personas
  platform_auth.py         # BrowserAuth & delegated Dictionary OBO
  db.py                    # WriteBehindStore + ReadOnlyDuckDBManager layer
  sync_worker.py           # Singleton PlatformSyncWorker CLI entrypoint
  models.py                # Pydantic schemas
  routers/                 # /api/v1/{auth,brand,portal,admin} & /health
  services/                # admin_audit, analytics, assistant, branding, dd_client, demo_handoff, pbi_sync, session_store, table_api_client (delegates to platform_core.table_api_client)
  ui/                      # Streamlit UI modules (chrome, i18n, state, overview, workspaces, search, assistant, assistant_results, cards, dialogs, admin)
locale/{en,fr}.json        # Bilingual catalog (100% key + placeholder parity)
charts/data-portal/        # platform-app Helm wrapper chart + strict values.schema.json
scripts/configure_env.py   # YAML -> .env and platform-app Helm values generator
tests/                     # Pytest backend, AppTest UI, write-behind, Helm, and locale parity suites
```

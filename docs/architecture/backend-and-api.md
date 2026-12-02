# Backend & API (`src/main.py`, `src/routers/`)

## FastAPI Application (`src/main.py`)

- **Middleware**: Uses `platform_core.middleware.CorrelationIDMiddleware` and `SecurityHeadersMiddleware` (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store`, strict CSP, production HSTS), plus `CORSMiddleware` strictly in `development` (`build_cors_origins` returns `[]` outside development).
- **Root Endpoint (`GET /`)**: Returns stateless API metadata JSON (no static SPA serving).

## API Routers

- `/health/live` & `/health/ready`: Verifies Redis ping + Read-Only DuckDB snapshot `SELECT 1`.
- `/api/v1/auth/*`: Entra OIDC BFF (`/login`, `/callback`, `/logout` via `RedisMSALSessionManager` / `BrowserAuth`), dev mock persona auth (`/personas`, `/mock-login`), `/me`, and `/demo-handoff`.
- `/api/v1/brand/*`: Public `/active` brand profile and `/logo/{asset_id}` serving (`X-Content-Type-Options: nosniff`).
- `/api/v1/portal/*`: Catalog bootstrap, workspaces, dashboards, unified search, Unity Catalog table inspection, Guided Helper, user shelf preferences, telemetry events, theme preference, and access requests.
- `/api/v1/admin/*`: Scoped admin operations enforcing `X-Target-Environment` (`409 Conflict` on mismatch), `Idempotency-Key` (Redis-backed), `X-Correlation-ID`, `AdminAuditStore`, utilization analytics & CSV export, catalog CRUD, access request resolution, and brand profile studio endpoints.

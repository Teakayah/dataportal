# Data Portal

Editorial front-door landing portal for **Power BI** workspaces, governed dashboards, and the **Business Data Dictionary** (Unity Catalog).

Built with **FastAPI**, **DuckDB**, and **React + TypeScript**, using the editorial ink-on-paper design system (`colors_and_type.css`, Fraunces + Manrope + JetBrains Mono, oxidized red `#B8362A` on warm paper `#FAF7F0`) and Kubernetes security posture shared with `datadictionnary`.

## Key Capabilities

- **Conditional Access (Push-Down SQL RBAC)**: Joins `user_data.portal_permissions` inside DuckDB against the caller's Microsoft Entra ID `groups` claim (or `SELECT_ALL_USERS`), with optional `include_discoverable=true` mode so users can preview restricted workspaces and submit access requests to data stewards.
- **Hybrid Power BI Catalog & Unity Catalog Lineage**: Combines curated governance metadata (stewards, linked Unity Catalog tables, domains, featured flags) with optional live Power BI REST API sync (`src/services/pbi_sync.py`) and three-tier Data Dictionary lookup (`src/services/dd_client.py`: `dd-api` HTTP -> shared read-only `dict.duckdb` -> `user_data.demo_uc_*`).
- **Unified Search (`⌘K` / `Ctrl+K`)**: Single search bar querying authorized Power BI workspaces, dashboards, and Data Dictionary Unity Catalog tables/columns (`GET /api/v1/portal/search`), logging zero-result queries to surface unmet demand.
- **Interactive "Where do I find X?" Guided Helper**: Three-step guided assistant (`src/services/assistant.py`) matching business questions (with domain synonym expansion and optional LLM summary enrichment) to Power BI dashboards, Unity Catalog tables, and data stewards.
- **Personal Reference Shelf, Dark/Light/System Mode & Bilingual UI (`EN` / `FR`)**: Per-user pinned Power BI reports, workspaces, and Unity Catalog tables plus recently opened assets (`user_data.portal_preferences`), `System` / `Light` / `Dark` theme persistence (`user_data.user_settings`), and canonical `locale/en.json` + `locale/fr.json` compiled into `frontend/src/generated_messages.ts` with WCAG 2.1 AA accessibility.
- **Versioned Company Branding (`GET /api/v1/brand/active`)**: Shared organization branding profile (company name, magic-byte-verified PNG/JPEG/WEBP logo upload, light & dark WCAG 2.1 AA contrast-validated color tokens, version history & rollback) published from `AdminBranding.tsx` or the Admin Console.
- **Scoped Admin API & Stewardship**:
  - Least-privilege admin roles (`operations_viewer`, `service_operator`, `brand_administrator`, `access_approver`, plus `admin` superset) with standardized `GET /api/v1/admin/status` and `GET /api/v1/admin/audit` endpoints, `X-Correlation-ID` propagation, `X-Target-Environment` `409` mismatch protection, and `Idempotency-Key` deduplication.
  - DAU / WAU / MAU, department breakdown, top opened assets, and zero-result search gaps (`src/services/analytics.py`).
  - No-code Admin Catalog Manager (`AdminCatalog.tsx`) for workspaces, dashboards, Entra group permissions, catalog notices, access request approvals, and Power BI sync.
  - **Role Preview Simulator (`X-Simulate-Groups`)**: Admin-only live preview of conditional access as any department persona or custom Entra group combination, protected by defense-in-depth (`require_admin` and `require_admin_role` ignore simulation headers; non-admins receive `403`).
  - **Databricks Outbox & CSV Export**: Enqueues utilization snapshots into `user_data.pending_sync` for `dd-sync-worker` (`data_governance.dictionary_cache.portal_utilization_events`) and streams raw telemetry via `GET /api/v1/admin/analytics/export.csv`.

## Architecture at a Glance

Data Portal sits at `/` behind the shared `nginx` Ingress (`k8s/ingress-portal.yaml`), routing `/dictionary` to `dd-service:8501` (Streamlit UI) and `/mcp` to `dd-api-service:8080` (companion FastAPI).

```mermaid
graph TD
    User[Business User] -->|HTTPS| Ingress[dd-portal-ingress]
    Ingress -->|/| Portal[dd-portal :8000\nFastAPI + React SPA]
    Ingress -->|/dictionary| DDApp[dd-service :8501]
    Ingress -->|/mcp| DDAPI[dd-api-service :8080]

    Portal -->|JWKS + Graph overage| Entra[Microsoft Entra ID]
    Portal -->|SQL push-down RBAC| PortalDB[(portal_user_data.duckdb)]
    Portal -->|Tier 1 HTTP Bearer / Tier 2 RO DuckDB| DDAPI
    Portal -->|Optional Client Credentials| PBI[Power BI REST API]
    Portal -->|pending_sync outbox| SyncWorker[dd-sync-worker -> Databricks]
```

See [ARCHITECTURE.md](ARCHITECTURE.md) and [`docs/architecture/`](docs/architecture/backend-and-api.md) for detailed component diagrams and data flows.

## Prerequisites

- **Python** 3.11+
- **Node.js** 22+ (required for `scripts/build_frontend.mjs`, which uses Node's `stripTypeScriptTypes` in offline mode or delegates to `vite` when `frontend/node_modules` is installed)
- **Playwright Chromium** (optional, for running `tests/test_ui_e2e.py`)

## Configuration Reference

Copy `.env.example` to `.env` for local development. All variables are read dynamically by `src/config.py`:

| Variable | Default (`src/config.py` / `.env.example`) | Description |
| :--- | :--- | :--- |
| `ENVIRONMENT` | `development` | Runtime mode (`development` or `production`). Enables `Strict-Transport-Security` header in `production`. |
| `GIT_SHA` | `unknown` | Build commit SHA reported by `GET /api/v1/admin/status`. |
| `ENABLE_MOCK_AUTH` | `true` | Enables `mock-<persona>` tokens and `/api/v1/auth/{personas,mock-login}` **only** when `ENVIRONMENT=development`. |
| `DEMO_DATA` | `true` | Enables initial demo dataset seeding (`is_demo_mode()`). When `true` and `portal_workspaces` is empty, seeds demo workspaces, dashboards, UC tables, notices, and events. |
| `TENANT_ID` | `""` | Microsoft Entra ID tenant ID used for JWKS (`login.microsoftonline.com/{TENANT_ID}/discovery/v2.0/keys`) and issuer validation. |
| `CLIENT_ID` | `""` | Entra ID application (client) ID. |
| `CLIENT_SECRET` | `""` | Entra ID client secret for OIDC configuration. |
| `API_AUDIENCE` | `""` (falls back to `CLIENT_ID`) | Expected `aud` claim when decoding Entra ID RS256 JWTs. |
| `REDIRECT_URI` | `http://localhost:8000/api/v1/auth/callback` | OIDC redirect URI. |
| `ADMIN_GROUPS` | `admin_group,mock_admin_group` | Comma-separated Entra group IDs/names granted administrator privileges (`require_admin`, catalog CRUD, analytics, simulator). |
| `EDITOR_GROUPS` | `editor_group,finance_group,research_group,hr_group,it_group,admin_group,mock_admin_group` | Comma-separated Entra group IDs/names granted editor role (`UserProfile.is_editor`). |
| `DUCKDB_CATALOG_PATH` | `./data/dict.duckdb` | Path to shared read-only `datadictionnary` DuckDB (`tables_metadata` + `permissions_cache`) for Tier 2 fallback. |
| `USER_DATA_PATH` | `./data/portal_user_data.duckdb` | Path to Data Portal's DuckDB store (`user_data.*`). |
| `DD_APP_URL` | `http://localhost:8501` | Companion Data Dictionary UI URL (`/dictionary` in Kubernetes). |
| `DD_API_URL` | `http://localhost:8080` (`.env.example`) / `""` (`src/config.py`) | Companion `dd-api` base URL (`http://dd-api-service:8080` in Kubernetes); leave blank to use local DuckDB fallback. |
| `DD_API_REQUIRED` | `false` | Set `true` for joint local dev or Compose so Dictionary's API is the sole catalog source and Portal shows an unavailable notice if the API cannot return the user's catalog. |
| `DD_DEMO_PERSONAS_PATH` | `""` | Path to Data Dictionary's shared persona manifest (`src/demo/personas.json`) for joint local dev / Compose. Enables the shared 5 demo identities and implies `DD_API_REQUIRED=true`. |
| `PBI_TENANT_ID` | `""` | Optional Power BI Service Principal tenant ID for live `/v1.0/myorg/groups` sync. |
| `PBI_CLIENT_ID` | `""` | Optional Power BI Service Principal client ID. |
| `PBI_CLIENT_SECRET` | `""` | Optional Power BI Service Principal client secret. |
| `ASSISTANT_LLM_ENDPOINT` | `""` | Optional HTTP `POST` JSON endpoint to enrich Guided Helper summary text (`used_llm: true`). |
| `ASSISTANT_LLM_API_KEY` | `""` | Optional Bearer token sent to `ASSISTANT_LLM_ENDPOINT`. |
| `ALLOWED_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000,http://localhost:5173,http://127.0.0.1:5173` (`.env.example` / dev) / `[]` (non-dev) | Comma-separated CORS allowed origins (`*` is stripped so credentials are never paired with wildcards). |
| `PORT` | `8000` (`Dockerfile`) | Container listening port used by `uvicorn`. |

### Single-File Environment Configuration (`portal.config.example.yaml`)

To integrate Data Portal into a new local, staging, or production environment from one file, copy [`portal.config.example.yaml`](portal.config.example.yaml) to `portal.config.yaml` (gitignored), adjust your Entra ID, DuckDB, companion Data Dictionary, and Kubernetes values, and render `.env` and `rendered-k8s/`:

```bash
cp portal.config.example.yaml portal.config.yaml
python scripts/configure_env.py portal.config.yaml --out-env .env --out-k8s rendered-k8s --emit-configmap
```

Pass `--env-file .env` when running `uvicorn` locally or `docker run --env-file .env` so generated `.env` values are loaded automatically (`src/config.py` reads `os.getenv` directly). `--emit-configmap` writes only non-secret keys into `rendered-k8s/configmap-portal.yaml`; secrets (`CLIENT_SECRET`, `PBI_CLIENT_SECRET`, `ASSISTANT_LLM_API_KEY`) must still be supplied via `dd-secrets`.

## Local Development & Frontend Build

### 1. Install Python dependencies

Install pinned production dependencies (or include `requirements-dev.txt` for pytest, Playwright, `axe-playwright-python`, and YAML/crypto test tooling):

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

### 2. Build the frontend bundle

Run the cross-environment build script (uses Vite if `frontend/node_modules/.bin/vite` is installed, otherwise runs the built-in zero-dependency TSX transpiler + Node `stripTypeScriptTypes` bundler to produce `frontend/dist/assets/app.js`):

```bash
node scripts/build_frontend.mjs
```

Optional Vite HMR dev server (proxies `/api` and `/health` to `http://localhost:8000`):

```bash
cd frontend
npm install
npm run dev
```

### 3. Run the FastAPI server

```bash
cp .env.example .env
uvicorn src.main:app --host 0.0.0.0 --port 8000 --env-file .env --reload
```

Open `http://localhost:8000` and select any development Entra persona (`Finance`, `Research`, `HR`, `IT`, or `Admin`).

For **joint local development** alongside Data Dictionary (`dd-api`), set `DD_API_URL=http://localhost:8080`, `DD_API_REQUIRED=true`, and `DD_DEMO_PERSONAS_PATH=../datadictionnary/src/demo/personas.json` in `.env` so both services share the exact 5 `@research-org.ca` personas and Portal queries Dictionary's REST API exclusively.

## Testing

Pytest configuration lives in `pytest.ini` (`testpaths = tests`, registering the `performance` marker). Run the full backend, accessibility, security, performance, and Playwright E2E suite:

```bash
pytest -v
```

To run only performance and concurrency regression tests:

```bash
pytest -v -m performance tests/test_performance.py
```

Test suites:
- [`tests/test_auth_and_rbac.py`](tests/test_auth_and_rbac.py): Unauthenticated `401` checks, per-department push-down RBAC, discoverable vs hidden workspaces, table detail RBAC, and admin simulator / non-admin `403` defense.
- [`tests/test_portal_api.py`](tests/test_portal_api.py): Unified search, zero-result query gap logging, guided assistant recommendations, pins/recents, `workspace_id` filtering, `X-Simulate-Groups` telemetry suppression, and access request creation.
- [`tests/test_admin_and_analytics.py`](tests/test_admin_and_analytics.py): Non-admin `403` blocks across all `/api/v1/admin/*` endpoints, workspace/dashboard/announcement CRUD (`POST`/`PUT`/`DELETE` + `400`/`404` guards) + access approval granting `VIEW` permissions, Power BI sync, Databricks `user_data.pending_sync` queueing, and CSV export.
- [`tests/test_services_and_security.py`](tests/test_services_and_security.py): Security, RBAC, and service unit/API tests covering `src/auth.py` (production mock-auth guard, real `python-jose` RS256 JWKS signature/claim/kid-rotation validation, OAuth2 OBO Graph overage + `503` handling, `X-CSRF-Token` enforcement, department inference), `src/routers/auth_router.py` (OIDC PKCE/state `/login` + `/callback`, `HttpOnly`/`SameSite`/`Secure` cookies), `src/db.py` (`DEMO_DATA=false` empty-schema guard, ACL inheritance, cascade delete, `is_discoverable` access-request guard, `has_access=False` metadata scrubbing), `src/services/*` (CSV formula sanitization, URL validation, `dd_client` escaping, `assistant` LLM guards, dynamic `ADMIN_GROUPS` in `pbi_sync`), and `src/main.py` (`CSP`/`Permissions-Policy`/HSTS headers, CORS, SPA traversal guard, `/api/` `404`).
- [`tests/test_accessibility_and_i18n.py`](tests/test_accessibility_and_i18n.py): Locale key parity across `locale/{en,fr}.json` and `frontend/src/i18n.ts`, CSS contrast & reduced-motion rules, and Playwright + `axe-core` WCAG 2.1 AA audits (landmarks, skip link, `<dialog>` focus/Escape, `⌘K`, admin `tablist` arrow keys, `prefers-reduced-motion`).
- [`tests/test_deployment_and_config.py`](tests/test_deployment_and_config.py): `.env.example` / `src/config.py` alignment, config parsers, `k8s/*.yaml` deployment consistency (single-replica DuckDB `Recreate`, non-root UID `10001`, read-only rootfs, explicit `secretKeyRef`, split Ingress docs with `ingressClassName`, HPA `1`–`1`, PDB `maxUnavailable: 1`, SSRF-restricted NetworkPolicy), `portal.config.example.yaml` + `scripts/configure_env.py` renderer checks, and Helm `charts/data-portal/` + `values.yaml` validation.
- [`tests/test_performance.py`](tests/test_performance.py): `@pytest.mark.performance` regression tests covering API latency budgets, 8-worker concurrent load under DuckDB `_DB_LOCK`, synthetic 200-workspace/500-dashboard SQL push-down scalability, frontend bundle size budgets, and in-process Playwright `DOMContentLoaded`/render timings.
- [`tests/test_ui_e2e.py`](tests/test_ui_e2e.py): Headless Chromium end-to-end test spinning up a live `uvicorn` server on a random port and exercising sign-in, modals, role simulation, discoverable toggles, search, guided assistant, EN/FR toggle, and stewardship tabs.

## CI/CD Pipelines (`.github/workflows/`)

- [`.github/workflows/ci.yml`](.github/workflows/ci.yml): Runs on `push` / `pull_request` to `main` across 5 jobs:
  - `backend-tests`: Python 3.11 bytecode check (`compileall`) and backend/security/config tests.
  - `frontend-e2e-a11y`: Node 22 frontend bundle (`scripts/build_frontend.mjs` + `node --check`), Playwright Chromium install, `test_accessibility_and_i18n.py`, and `test_ui_e2e.py`.
  - `performance-tests`: Builds `frontend/dist/` and runs `pytest -v -m performance tests/test_performance.py`.
  - `docs-and-i18n-checks`: Asserts 100% key parity between `locale/en.json` and `locale/fr.json` and zero broken relative links across `README.md`, `ARCHITECTURE.md`, and `docs/**/*.md`.
  - `security-and-manifests`: Runs `pip-audit -r requirements.txt`, `bandit -r src -ll -q`, Kubernetes YAML invariants, `kubeconform -strict`, and `docker build` runtime image verification (ensuring `pytest`/`playwright` are absent from the runtime stage).
- [`.github/workflows/cd.yml`](.github/workflows/cd.yml): Builds and pushes the multi-stage container image to GHCR, scans by digest with Trivy (uploading SARIF and failing on `CRITICAL`/`HIGH`), renders and `kubeconform`-validates Kubernetes manifests, and gates production deployment (`kubectl apply`) behind the `production` GitHub environment (requiring repository variable `KUBE_ENABLED=true` and secret `KUBE_CONFIG_DATA` containing base64-encoded kubeconfig to run `kubectl`).

## Docker Build & Run

`Dockerfile` uses a multi-stage build (`node:22-slim` for `scripts/build_frontend.mjs`, then `python:3.11-slim` with `ARG NODE_IMAGE`/`PYTHON_IMAGE` supporting `@sha256:` digest overrides, installing runtime-only `requirements.txt` and running as non-root `10001:10001` with `--workers 1` for DuckDB's single-writer lock):

```bash
docker build -t data-portal:local .
docker run --rm -p 8000:8000 \
  -e ENVIRONMENT=development \
  -e ENABLE_MOCK_AUTH=true \
  -v "$(pwd)/data:/data" \
  -e USER_DATA_PATH=/data/portal_user_data.duckdb \
  data-portal:local
```

## Kubernetes Deployment (`k8s/`)

Deploys alongside `datadictionnary` in `namespace: data-dictionary` (assumes `data-dictionary` Namespace, `dd-data` PVC, `dd-config` ConfigMap, and `dd-secrets` Secret already exist; render `${IMAGE_TAG}` via CD or `envsubst` before applying):

```bash
# Example using manifests rendered by CD (rendered-k8s/):
kubectl apply -f rendered-k8s/
```

Included manifests:
- [`k8s/deployment-portal.yaml`](k8s/deployment-portal.yaml): `dd-portal` Deployment (`replicas: 1`, `strategy: Recreate` for DuckDB's exclusive PVC lock, `readOnlyRootFilesystem: true`, `runAsUser: 10001`, `automountServiceAccountToken: false`, `RuntimeDefault` seccomp, shared `dd-data` PVC at `/data`, explicit `configMapKeyRef`/`secretKeyRef` env vars, startup/liveness/readiness probes).
- [`k8s/service-portal.yaml`](k8s/service-portal.yaml): `dd-portal-service` (`ClusterIP` port `8000`).
- [`k8s/ingress-portal.yaml`](k8s/ingress-portal.yaml): Two Ingress resources (`dd-portal-ingress` for `/mcp` and `/` with `60s` proxy timeouts; `dd-dictionary-ingress` for `/dictionary` with `3600s` WebSocket timeouts), both enforcing `force-ssl-redirect`, rate limiting (`limit-rps: "20"`), `cert-manager` TLS (`datadictionary.internal`), and baseline security headers.
- [`k8s/networkpolicy-portal.yaml`](k8s/networkpolicy-portal.yaml): Ingress from `ingress-nginx:8000`; egress to `TCP/443` excluding RFC1918 + `169.254.169.254/32` metadata IPs, `dd-api:8080`, and `kube-system` CoreDNS (`UDP/TCP 53`).
- [`k8s/hpa-portal.yaml`](k8s/hpa-portal.yaml): `dd-portal-hpa` (`minReplicas: 1`, `maxReplicas: 1` while backed by embedded DuckDB).
- [`k8s/pdb-portal.yaml`](k8s/pdb-portal.yaml): `dd-portal-pdb` (`maxUnavailable: 1` so node drains are not deadlocked).

### Helm Deployment ([`values.yaml`](values.yaml) & `charts/data-portal/`)

To deploy via Helm using a single top-level configuration file, copy [`values.yaml`](values.yaml) to a gitignored override file (e.g., `values.prod.yaml`), set your environment values, and install or upgrade into your target namespace:

```bash
cp values.yaml values.prod.yaml
helm lint ./charts/data-portal -f values.prod.yaml
helm upgrade --install dd-portal ./charts/data-portal \
  -n data-dictionary --create-namespace \
  -f values.prod.yaml
```

- **Shared `datadictionnary` cluster (default)**: Reuses existing `dd-data` PVC (`persistence.existingClaim: dd-data`), `dd-config` ConfigMap (`configMap.create: false`), and `dd-secrets` Secret (`secrets.create: false`).
- **Standalone install**: Set `configMap.create=true`, `persistence.existingClaim=""`, `persistence.create=true`, and pass secrets via `--set secrets.create=true --set secrets.clientSecret=...` (or pre-create `dd-secrets`).

## Accessibility Summary

Data Portal supports bilingual English/French localization (`EN` / `FR`) and **WCAG 2.1 AA** accessibility across semantic landmarks, keyboard navigation (`⌘K` search, Escape modal dismissal, visible `:focus-visible` rings), ARIA roles and live status announcements, form labels, high-contrast ink-on-paper tokens, and `prefers-reduced-motion` support. See [docs/accessibility.md](docs/accessibility.md) for the complete accessibility guide.

## Documentation Index

- [ARCHITECTURE.md](ARCHITECTURE.md) — System overview, topology, and cross-cutting flows
- [docs/architecture/backend-and-api.md](docs/architecture/backend-and-api.md) — FastAPI routes, middleware, configuration, and Guided Helper service
- [docs/architecture/auth-and-rbac.md](docs/architecture/auth-and-rbac.md) — Entra ID JWT validation, Graph overage, push-down SQL RBAC, and admin simulator
- [docs/architecture/data-storage-and-sync.md](docs/architecture/data-storage-and-sync.md) — DuckDB `user_data.*` schema, Power BI sync, 3-tier Data Dictionary lookup, and Databricks outbox
- [docs/architecture/frontend-and-i18n.md](docs/architecture/frontend-and-i18n.md) — React/TypeScript SPA, editorial design system, dual build pipeline, and EN/FR i18n
- [docs/architecture/kubernetes-and-security.md](docs/architecture/kubernetes-and-security.md) — Dockerfile, Kubernetes manifests, NetworkPolicy, and container hardening
- [docs/accessibility.md](docs/accessibility.md) — WCAG 2.1 AA accessibility patterns, keyboard shortcuts, and testing guidance
- [docs/decisions/README.md](docs/decisions/README.md) — Architecture Decision Records (ADR-001 through ADR-006)

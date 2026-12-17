# Data Portal

An editorial front-door portal connecting **Power BI** workspaces and reports with the **Databricks Business Data Dictionary**, company branding, utilization analytics, and governed access stewardship.

Built with **Python 3.11**, **Streamlit** (`platform-ui`), **FastAPI** (`platform-core`), **Redis Write-Behind + Read-Only DuckDB Snapshots**, and the **Editorial ink-on-paper design system** (`#B8362A` on `#FAF7F0` / `#161412`).

---

## Key Capabilities

- **Personalized Home & Reference Shelf**: Pinned Power BI reports, workspaces, and Unity Catalog datasets, recently opened items, featured dashboards, targeted announcements, and verified dataset count (`platform_core.outbox.WriteBehindStore` + `ReadOnlyDuckDBManager`).
- **Dashboards & Workspaces**: Entra group-scoped workspace and dashboard catalog with an *"Include discoverable workspaces"* toggle and inline **Request Access** form.
- **Unified Search**: Single query across authorized Power BI workspaces/dashboards and Data Dictionary Unity Catalog tables, with zero-result gap telemetry.
- **Guided Helper ("Where do I find X?")**: Intent + business area + plain-language question returning matching dashboards, verified datasets, and responsible data stewards.
- **Admin Role Simulator Bar**: Strictly gated on `user.is_admin`, allowing administrators to preview any department view while suppressing telemetry writes.
- **Stewardship Admin**:
  - **Utilization Insights**: DAU/WAU/MAU KPIs, department breakdown, top assets, zero-result search gaps, RFC 4180 CSV export (formula-injection protected), Databricks sync outbox trigger, and Power BI catalog sync.
  - **Catalog & Access Requests**: Approve/reject access requests (with optional security group grant), register/update workspaces & dashboards, and publish targeted announcements.
  - **Search gaps**: Open the drill-down below the zero-result rate to see the most frequent misses, total searches for each phrase, and the date of the last miss. Choose a 7- or 30-day window.
- **Company branding**: Edit the shared brand in **Admin Console → Branding Studio**. Data Portal displays the published profile and serves its versioned brand API and validated logo assets.
- **Full EN / FR Bilingual Coverage & Theme Toggle**: `locale/{en,fr}.json` parity (`platform_ui.i18n`, `fr-CA` formatting) and `System` / `Light` / `Dark` theme persistence (`platform_core.preferences.ThemePreferenceStore`) with in-place session state preservation.

---

## Architecture Overview

```mermaid
flowchart LR
    User["Browser"] -->|Cookie Affinity| UI["Streamlit Portal UI\n(app.py + platform-ui, :8501)"]
    User -->|Bearer / OIDC| API["Stateless Portal API\n(src/main.py + platform-core, :8000)"]
    UI -->|Read / Write| Redis["Redis (TLS + Auth + AOF)\nSession + Overlay + stream:pending_sync"]
    API -->|Read / Write| Redis
    UI -->|read_only=True| Duck["RO DuckDB Snapshot\n(Generation-tracked)"]
    API -->|read_only=True| Duck
    Redis -->|XREADGROUP| Worker["PlatformSyncWorker\n(python -m src.sync_worker, replicas: 1)"]
    Worker -->|MERGE INTO / DELETE| WH["Databricks SQL Warehouse"]
    Worker -->|rebuild_ro_snapshot| Duck
    API <-->|OBO / REST| DD["Data Dictionary API (:8080)"]
```

---

## Local Quickstart (Python 3.11)

1. **Install dependencies** (with `data-platform-common` packages `platform-core` and `platform-ui` available):

```bash
pip install -r requirements-dev.txt
```

2. **Copy and configure `.env`**:

```bash
cp .env.example .env
# Or generate from YAML:
python scripts/configure_env.py portal.config.example.yaml --out-env .env --out-helm-values values.dev.yaml
```

3. **Run the Streamlit UI** (in dev mock mode `ENVIRONMENT=development ENABLE_MOCK_AUTH=true`):

```bash
ENVIRONMENT=development ENABLE_MOCK_AUTH=true python -m src.streamlit_app --server.port 8501
```

4. **Run the Stateless Portal API** (optional / companion REST API for Data Dictionary & Admin Console):

```bash
ENVIRONMENT=development ENABLE_MOCK_AUTH=true uvicorn src.main:app --host 0.0.0.0 --port 8000
```

5. **Run the Sync Worker** (drains `stream:pending_sync` and rebuilds the RO DuckDB snapshot):

```bash
python -m src.sync_worker
```

---

## Deployment & Security Posture

- **Pure Python 3.11 Container (`Dockerfile`)**: Non-root `10001:10001`, zero Node.js/React/Vite build stage, `AIRGAPPED_MODE=true` local font stack.
- **Helm Chart (`charts/data-portal/`)**: Thin wrapper referencing `platform-app` from `data-platform-common`:
  - Streamlit UI Deployment + cookie-affinity Ingress (`PORTAL_AFFINITY`)
  - Stateless Portal API Deployment + HPA (`minReplicas: 2`)
  - Singleton `sync-worker` Deployment (`replicas: 1`, `Recreate` strategy)
  - Authenticated TLS Redis with AOF persistence
  - Strict `values.schema.json` blocking `enableMockAuth: true` outside development, `envFrom`, root execution, and non-TLS Redis in staging/production.
- **CI/CD (`.github/workflows/{ci,cd}.yml`)**: Calls `data-platform-common` reusable Python CI (Ruff, Bandit, pip-audit, locale parity, pytest) and Helm/Container CD (Trivy + digest-pinned deploy).

---

## Optional Discovery-to-API Self-Service (`TABLE_DATA_API_URL`)

Set `TABLE_DATA_API_URL` (and optionally `TABLE_DATA_API_MOCK_TOKEN` in development) to enable **API Available** badges in Guided Helper table cards (`src/ui/assistant_results.py`, `src/ui/cards.py`), quickstart `curl`/`Python`/`/schema` snippet drawers, and the self-service **Request API Publication** workflow (`POST /api/v1/tables/publication-requests`) inside table definition dialogs (`src/ui/dialogs.py`). Calls delegate through `src/services/table_api_client.py` → `platform_core.table_api_client` with a 60 s in-memory TTL cache keyed by `(base_url, sha256(bearer_token))` and forward the signed-in caller's bearer token (`table_api_access_token(user)`). Unset leaves Data Portal's catalog UI cleanly unchanged.

---

## Running Tests

```bash
pytest tests/ -q
```

# ADR-003: Hybrid Power BI Catalog & Companion Data Dictionary Three-Tier Fallback

- **Status:** Accepted
- **Date:** 2026-11-15
- **Components:** `src/services/pbi_sync.py`, `src/services/dd_client.py`, `src/db.py`

## Context

Data Portal bridges two metadata ecosystems:
1. **Power BI** (workspaces and reports, optionally synced from the Power BI REST API using Service Principal credentials).
2. **Business Data Dictionary (`datadictionnary`)** (Unity Catalog tables, columns, and permissions exposed via `dd-api` or a shared read-only `dict.duckdb` file).

In production, external APIs (`api.powerbi.com` or `dd-api`) may be temporarily unreachable or intentionally omitted in air-gapped/local environments. Furthermore, Power BI's native API does not store Data Portal's curated governance metadata (data steward emails, linked Unity Catalog tables, domains, featured flags, or custom discoverability).

## Decision

1. **Hybrid Power BI Sync (`run_powerbi_sync`)**:
   - When `PBI_TENANT_ID`, `PBI_CLIENT_ID`, and `PBI_CLIENT_SECRET` are configured, acquire a Service Principal token via `client_credentials` (`https://analysis.windows.net/powerbi/api/.default`) and pull workspaces (`/v1.0/myorg/groups`) and reports (`/v1.0/myorg/groups/{guid}/reports`).
   - Match existing rows by `pbi_workspace_guid` / `pbi_report_guid` and update only Power BI-owned fields (`name`, `embed_or_deep_url`, `last_synced_at`, `last_refreshed_at`), **preserving** curated attributes (`linked_tables`, `steward_email`, `domain`, `portal_permissions`, `is_featured`, `is_discoverable`).
   - If credentials are absent or the Power BI REST API fails, gracefully fall back to `curated_hybrid_reconciliation`, refreshing timestamps and recording a `pbi_sync_audit` entry in `user_data.pending_sync`.
2. **Three-Tier Data Dictionary Resolution (`src/services/dd_client.py`)**:
   - **Tier 1 (`dd-api` HTTP)**: When `DD_API_URL` is configured, a `bearer_token` is present, and `not is_simulating`, call `dd-api` (`GET /api/v1/tables`, `GET /api/v1/search`, `GET /api/v1/tables/{c}/{s}/{t}`) with a 3.5s timeout and the user's Bearer token.
   - **Tier 2 (Shared read-only DuckDB)**: On `dd-api` failure/unavailability (or during admin simulation), if `DUCKDB_CATALOG_PATH` exists and contains `tables_metadata`, open it `read_only=True` and join `tables_metadata` with `permissions_cache` using SQL push-down RBAC.
   - **Tier 3 (Portal Demo UC Cache)**: Fall back to `user_data.demo_uc_tables`, `user_data.demo_uc_columns`, and `user_data.demo_uc_permissions` in `USER_DATA_PATH`.

## Alternatives Considered

- **Hard dependency on live Power BI & `dd-api`**: Would break local development, CI/CD E2E tests, and degrade portal availability whenever a downstream service restarts.
- **Full overwrite on Power BI sync**: Would erase steward-curated `linked_tables` lineage and custom Entra RBAC grants on every sync run.

## Consequences

- **Positive:** Zero-downtime degradation across local dev, tests, and production; preserves human-curated governance enrichments alongside automated Power BI discovery.
- **Negative / Constraints:** Tier 2 (`tables_metadata` fallback) returns default placeholder values for `dq_score` (`"—"`) and `steward_email` (`"data.steward@acme.com"`) because `tables_metadata` does not store those portal-specific columns; `get_table_detail` falls back from Tier 1 directly to Tier 3 (`user_data.demo_uc_*`).

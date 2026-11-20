# Data Storage, Catalog Sync & Databricks Outbox

Data Portal uses embedded **DuckDB** (`USER_DATA_PATH`) for operational persistence and analytics, integrates with **Power BI REST API** and the companion **Business Data Dictionary** (`dd-api` / shared `dict.duckdb`), and decouples Databricks write-backs via an outbox table (`user_data.pending_sync`).

## DuckDB Connection & Locking (`src/db.py`)

- `get_connection(db_path=None)` maintains a process-local cache (`_CONNECTIONS`) keyed by `USER_DATA_PATH` and guards all reads/writes with a reentrant lock (`_DB_LOCK = threading.RLock()`).
- On first access for a path (`_INITIALIZED_PATHS`), `_init_schema_and_seed` creates the `user_data` schema and all 11 tables, and when `DEMO_DATA=true` (`is_demo_mode()`) seeds initial Power BI workspaces, dashboards, RBAC grants, demo Unity Catalog tables/columns/permissions, announcements, pins, an initial pending access request, and 14 days of realistic utilization events if `user_data.portal_workspaces` is empty.
- On existing databases, `_refresh_user_facing_notices` keeps the three default notice rows (`ann-uc-sync`, `ann-ltv-v2`, `ann-q4-close`) updated with user-facing copy.
- `reset_connections()` closes and clears cached handles for test isolation.

## Schema Reference (`user_data.*`)

| Table | Primary Key | Purpose |
| :--- | :--- | :--- |
| `user_data.portal_workspaces` | `workspace_id` | Power BI workspaces (`name`, `description`, `domain`, `steward_email`, `pbi_workspace_guid`, `workspace_url`, `is_discoverable`, `sync_source`, `last_synced_at`). |
| `user_data.portal_dashboards` | `dashboard_id` | Power BI dashboards/reports (`workspace_id`, `report_type`, `pbi_report_guid`, `embed_or_deep_url`, `refresh_cadence`, `is_featured`, `is_discoverable`, JSON `linked_tables`, JSON `tags`). |
| `user_data.portal_permissions` | `(asset_type, asset_id, principal)` | RBAC grants (`asset_type` in `workspace`/`dashboard`, `principal` = Entra group or `SELECT_ALL_USERS`, `privilege` = `VIEW`/`ADMIN`). |
| `user_data.portal_announcements` | `announcement_id` | Targeted catalog notices (`category`: `notice`/`release`/`maintenance`, JSON `target_groups`, `is_active`). |
| `user_data.portal_preferences` | `(user_oid, asset_type, asset_id, pref_type)` | Per-user reference shelf `pin` and `recent` items (capped at 15 most recent on read). |
| `user_data.access_requests` | `request_id` | Self-service access requests (`pending`, `approved`, `rejected`) routed to the asset's `steward_email`. |
| `user_data.portal_events` | `event_id` | Utilization telemetry (`page_view`, `dashboard_open`, `workspace_open`, `dictionary_handoff`, `search`, `assistant_query`, `access_request`) with `query_text`, `results_count`, and UTC `timestamp`. |
| `user_data.pending_sync` | `sync_id` | Outbox queue for `dd-sync-worker` (`entity_type`, `entity_id`, `payload_json`, `status`, `created_at`, `created_by`). |
| `user_data.demo_uc_tables` | `full_name` | Fallback Unity Catalog table summaries (`catalog_name`, `schema_name`, `table_name`, `dq_score`, `dq_status`, `steward_email`, `domain`). |
| `user_data.demo_uc_columns` | `(table_full_name, column_name)` | Fallback column definitions (`data_type`, `description`). |
| `user_data.demo_uc_permissions` | `(table_full_name, principal)` | Fallback Unity Catalog table RBAC grants. |

## Hybrid Power BI Sync (`src/services/pbi_sync.py`)

```mermaid
sequenceDiagram
    actor Admin
    participant API as POST /api/v1/admin/pbi-sync
    participant Sync as run_powerbi_sync
    participant Entra as Entra OAuth2 Token
    participant PBI as Power BI REST API
    participant DB as DuckDB (user_data)

    Admin->>API: Trigger sync
    API->>Sync: run_powerbi_sync(admin.email)
    alt PBI_TENANT_ID, PBI_CLIENT_ID, PBI_CLIENT_SECRET set
        Sync->>Entra: client_credentials grant
        Entra-->>Sync: Access token
        Sync->>PBI: GET /v1.0/myorg/groups & /reports
        PBI-->>Sync: Workspaces + reports JSON
        Sync->>DB: Upsert by pbi_workspace_guid / pbi_report_guid\n(preserve curated steward, domain, linked_tables, permissions)
        Sync-->>API: sync_mode = "live_powerbi_rest_api"
    else Credentials missing or API error
        Sync->>DB: Update last_synced_at & insert pbi_sync_audit into pending_sync
        Sync-->>API: sync_mode = "curated_hybrid_reconciliation"
    end
```

## Companion Data Dictionary Resolution (`src/services/dd_client.py`)

Every Data Dictionary call (`list_authorized_tables`, `search_tables`, `get_table_detail`) validates Unity Catalog identifiers against `^[A-Za-z0-9_.-]+$` (URL-encoding path segments via `urllib.parse.quote(..., safe="")`) and resolves across three ordered tiers:

1. **Tier 1 — Live `dd-api` HTTP (`DD_API_URL`)**: Used when `DD_API_URL` is non-empty, `bearer_token` is present, and `not is_simulating` (`3.5s` timeout, forwards `Authorization: Bearer <token>`). Calls `/api/v1/tables`, `/api/v1/search?q=...`, and `/api/v1/tables/{catalog}/{schema}/{table}`.
2. **Tier 2 — Shared Read-Only `dict.duckdb` (`DUCKDB_CATALOG_PATH`)**: Used by `_query_local_uc_tables` if `DUCKDB_CATALOG_PATH` exists on disk and contains `tables_metadata`. Opens DuckDB with `read_only=True` and joins `tables_metadata` with `permissions_cache` (limit 200 rows).
3. **Tier 3 — Portal Demo UC Tables (`user_data.demo_uc_*`)**: Used when neither `dd-api` nor `dict.duckdb` is available (and by `get_table_detail` whenever Tier 1 is skipped/unreachable). Supports column-level search in `search_tables` via `EXISTS` subquery against `user_data.demo_uc_columns`.

## Telemetry, Insights & Databricks Outbox (`src/services/analytics.py`)

- **Event Capture (`record_event`)**: Writes user actions (`page_view`, `dashboard_open`, `workspace_open`, `dictionary_handoff`, `search`, `assistant_query`, `access_request`) to `user_data.portal_events`.
- **Insights Aggregation (`get_utilization_insights`)**: Computes DAU (1d), WAU (7d), MAU (`days`, default 30d), total events, Power BI opens, Data Dictionary handoffs, zero-result search rate, pending access requests, pending sync queue depth, department breakdown, top 10 assets, top 15 zero-result search queries, and a 14-day daily trend.
- **Databricks Outbox (`enqueue_databricks_utilization_sync`)**: Serializes the 30-day insights JSON into `user_data.pending_sync` (`entity_type = 'portal_utilization_snapshot'`, `status = 'pending'`), targeting `data_governance.dictionary_cache.portal_utilization_events` for asynchronous ingestion by `dd-sync-worker`.
- **CSV Export (`export_events_csv`)**: Exports raw `user_data.portal_events` rows over the requested `days` window as `portal_utilization.csv`, passing every cell through `_sanitize_csv_cell` (prefixing strings whose raw or leading-whitespace-stripped value begins with `=`, `+`, `-`, `@`, `\t`, or `\r` with `'`) to prevent spreadsheet formula injection.

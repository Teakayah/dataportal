# Data Storage & Write-Behind Sync (`src/db.py`, `src/sync_worker.py`)

## Redis Write-Behind + Read-Only DuckDB Snapshots

Web and API pods **never** open DuckDB in read-write mode:

- **Reads (`ReadOnlyDuckDBManager` + `WriteBehindStore.read_merged`)**:
  - `src/db.py` opens the published DuckDB snapshot via `platform_core.db.ReadOnlyDuckDBManager` (`read_only=True`).
  - Reads capture `(base_rows, generation)` via `read_table_with_generation()` and merge Redis overlay hashes via `WriteBehindStore.read_merged(..., snapshot_generation=generation)`.
  - If `SnapshotOutOfDate` is raised after a worker snapshot rebuild, `read_table_merged()` atomically calls `ro_db.swap_snapshot()` and retries.
- **Writes (`WriteBehindStore`)**:
  - All mutations across durable tables (`portal_workspaces`, `portal_dashboards`, `portal_permissions`, `portal_announcements`, `portal_preferences`, `access_requests`, `brand_profiles`, `brand_logos`, `user_settings`, `portal_events`, `admin_audit_log`, `portal_utilization_snapshots`, `ui_theme_preferences`) execute inside an atomic Redis `pipeline()` writing `portal_overlay:<table>`, appending to `stream:pending_sync`, and incrementing `cache_epoch`.
- **Singleton Sync Worker (`src/sync_worker.py`)**:
  - `PlatformSyncWorker` drains `stream:pending_sync` via consumer group to `DatabricksSQLWarehouseSink` (or `InMemoryWarehouseSink` in dev/test), dead-letters unrecoverable entries to `stream:pending_sync:dlq`, and calls `rebuild_ro_snapshot()` to publish a generation-tagged DuckDB file via `os.replace` and prune committed overlay revisions.

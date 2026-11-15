# ADR-005: Transactional Outbox (`pending_sync`) Queue for Databricks Utilization Write-Back

- **Status:** Accepted
- **Date:** 2026-11-15
- **Components:** `src/db.py`, `src/services/analytics.py`, `src/services/pbi_sync.py`, `src/routers/admin.py`

## Context

Portal administrators need visibility into portal adoption (DAU/WAU/MAU, Power BI opens, Data Dictionary handoffs, department breakdowns, and zero-result search gaps) and the ability to persist utilization snapshots and audit events into Databricks (`data_governance.dictionary_cache.portal_utilization_events`). However, the `dd-portal` web pod should not hold direct Databricks SQL Warehouse credentials, long-lived network connections, or synchronous write-back latency in user-facing or admin HTTP handlers—matching the `NetworkPolicy` in `k8s/networkpolicy-portal.yaml` and the companion `dd-sync-worker` pattern in `datadictionnary`.

## Decision

1. **Outbox Table (`user_data.pending_sync`)**: Record outbound sync jobs (`sync_id`, `entity_type`, `entity_id`, `payload_json`, `status`, `created_at`, `created_by`) in DuckDB on the shared `/data` PVC (`portal_user_data.duckdb`).
2. **Async Decoupling**:
   - `POST /api/v1/admin/sync-utilization` calls `enqueue_databricks_utilization_sync(admin.email)` to snapshot 30-day utilization insights into `user_data.pending_sync` with `status = 'pending'`, targeting `data_governance.dictionary_cache.portal_utilization_events`, and immediately returns the `sync_id` and `pending_queue_depth`.
   - `run_powerbi_sync` (in curated reconciliation mode) similarly enqueues a `pbi_sync_audit` record with `status = 'queued'`.
3. **CSV Fallback Export**: Provide `GET /api/v1/admin/analytics/export.csv` (`export_events_csv`) for immediate offline reporting or audit downloads without waiting for the sync worker.

## Alternatives Considered

- **Direct Databricks SQL Connector inside `dd-portal`**: Adds heavy driver dependencies (`databricks-sql-connector`), expands secret/egress surface area on the public-facing portal pod, and risks HTTP timeouts during warehouse cold starts.

## Consequences

- **Positive:** Fast, deterministic admin API responses; clean separation of duties between `dd-portal` and `dd-sync-worker`; works seamlessly in local/offline environments and tests.
- **Negative / Constraints:** Utilization snapshots are eventually consistent with Databricks until `dd-sync-worker` drains `user_data.pending_sync`.

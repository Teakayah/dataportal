# ADR-001: Embedded DuckDB Persistence with SQL Push-Down RBAC

- **Status:** Accepted
- **Date:** 2026-11-15
- **Components:** `src/db.py`, `src/routers/portal.py`, `src/services/dd_client.py`

## Context

Data Portal needs a lightweight, zero-ops operational store for Power BI workspace/dashboard metadata, Entra group permissions, announcements, user preferences (pins and recents), access requests, utilization events, and demo Unity Catalog tables. It also runs alongside `datadictionnary` in Kubernetes, where both workloads mount a shared `/data` PersistentVolumeClaim (`dd-data`).

Additionally, authorization rules must never leak restricted, non-discoverable assets to unauthorized callers, and must compose cleanly with `include_discoverable=true` (so restricted but discoverable workspaces/dashboards can be previewed for access requests without exposing hidden ones).

## Decision

1. **Embedded DuckDB (`user_data` schema)**: Store all portal operational state in a local DuckDB file (`USER_DATA_PATH`, defaulting to `./data/portal_user_data.duckdb` locally and `/data/portal_user_data.duckdb` in Kubernetes), guarded by an in-process `threading.RLock` (`_DB_LOCK`) over a cached connection map (`_CONNECTIONS`).
2. **SQL Push-Down RBAC**: Enforce group authorization inside DuckDB queries (`list_authorized_workspaces` and `list_authorized_dashboards` in `src/db.py`, and `_query_local_uc_tables` / `get_table_detail` in `src/services/dd_client.py`) by joining asset tables against `user_data.portal_permissions` (or `permissions_cache` / `user_data.demo_uc_permissions`) with parameterized `principal IN (...) OR principal = 'SELECT_ALL_USERS'` predicates.
3. **Discoverability Filter in SQL & Request Enforcement**: Apply `WHERE (ug.asset_id IS NOT NULL) OR (? = TRUE AND w.is_discoverable = TRUE)` directly in SQL so non-discoverable restricted assets (such as `ws-platform-finops` for non-IT users) are excluded before rows ever reach Python serialization. When `has_access=False`, `list_authorized_workspaces` and `list_authorized_dashboards` scrub sensitive URLs, GUIDs, `linked_tables`, and `required_groups`, and `create_access_request` (`POST /api/v1/portal/access-requests`) verifies `is_discoverable = TRUE` (or existing access) so hidden assets cannot be probed or requested.

## Alternatives Considered

- **External PostgreSQL database**: Adds managed database provisioning, connection pooling, credentials rotation, and NetworkPolicy surface area that are unnecessary for catalog metadata and telemetry at this scale.
- **In-memory Python filtering over full table scans**: Increases memory churn and risks accidental data leakage if a future endpoint forgets to filter a cached list.

## Consequences

- **Positive:** Single-container deployment with no external database dependency; sub-millisecond analytical queries for `get_utilization_insights`; consistent authorization semantics matching `datadictionnary`'s `permissions_cache` model; easy test isolation via `tmp_path` + `reset_connections()`.
- **Negative / Constraints:** DuckDB acquires an exclusive OS file lock per process on `USER_DATA_PATH`. Consequently, `Dockerfile` is configured with `--workers 1`, `k8s/deployment-portal.yaml` uses `replicas: 1` with `strategy.type: Recreate`, `k8s/hpa-portal.yaml` caps scaling at `1` replica, and `k8s/pdb-portal.yaml` sets `maxUnavailable: 1`. Horizontal multi-pod scaling requires migrating shared operational state (`portal_*`, `access_requests`, `pending_sync`) to a multi-writer database such as PostgreSQL.

"""Redis Write-Behind Overlay + Read-Only DuckDB Snapshot persistence layer."""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from fastapi import HTTPException, status
from platform_core.admin import AdminAuditStore, IdempotencyGuard
from platform_core.config import ConfigError, get_tenant_id, is_mock_auth_enabled
from platform_core.db import ReadOnlyDuckDBManager, build_snapshot_db
from platform_core.outbox import SnapshotOutOfDate, WriteBehindStore, run_with_snapshot_reload
from platform_core.preferences import SharedThemePreferences, THEME_PREFERENCES_TABLE, ThemePreferences
from platform_core.redis_client import InMemoryRedisClient, RedisClient, get_redis_client
from platform_core.sync_worker import (
    DatabricksSQLWarehouseSink,
    InMemoryWarehouseSink,
    PlatformSyncWorker,
    RedisDemoWarehouseSink,
    WarehouseSink,
)

from src.db_seed import _build_seed_tables
from src.config import (
    get_databricks_warehouse_config,
    get_environment,
    get_redis_url,
    get_user_data_path,
    is_demo_mode,
)

DEFAULT_COMPANY_NAME = "Data Platform"
DEFAULT_LOGO_URL = "/logo-mark.svg"
DEFAULT_LOGO_ALT_EN = "Company logo"
DEFAULT_LOGO_ALT_FR = "Logo de l'entreprise"
DEFAULT_THEME_MODE = "light"

# Every durable Portal table mapped to its primary key column.
PORTAL_DURABLE_TABLES: dict[str, str] = {
    "portal_workspaces": "workspace_id",
    "portal_dashboards": "dashboard_id",
    "portal_permissions": "perm_id",
    "portal_announcements": "announcement_id",
    "portal_preferences": "pref_id",
    "access_requests": "request_id",
    "brand_profiles": "version",
    "brand_logos": "asset_id",
    "user_settings": "user_oid",
    "portal_events": "event_id",
    "admin_audit_log": "event_id",
    "portal_utilization_snapshots": "sync_id",
    THEME_PREFERENCES_TABLE: "id",
}

DEMO_UC_TABLES: tuple[str, ...] = (
    "demo_uc_tables",
    "demo_uc_columns",
    "demo_uc_permissions",
)

ALL_SNAPSHOT_TABLES: tuple[str, ...] = tuple(PORTAL_DURABLE_TABLES.keys()) + DEMO_UC_TABLES
OUTBOX_STREAM = "portal:stream:pending_sync"

_RUNTIME_LOCK = threading.RLock()
_RUNTIME: Optional["PortalStorageRuntime"] = None
_MERGED_TABLE_CACHE: dict[str, tuple[int, tuple[int, int], list[dict[str, Any]]]] = {}


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    """Format a datetime (default: now UTC) as an ISO-8601 string with a trailing ``Z``."""
    val = dt or _utc_now()
    if val.tzinfo is None:
        val = val.replace(tzinfo=timezone.utc)
    return val.isoformat().replace("+00:00", "Z")


def _parse_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    return []


# Seed data builder moved to src/db_seed.py (re-exported via top import)

@dataclass
class PortalStorageRuntime:
    """Bundled runtime handles for Redis write-behind, RO DuckDB, idempotency, audit, and sync."""

    snapshot_path: Path
    redis: RedisClient
    outbox: WriteBehindStore
    ro_db: ReadOnlyDuckDBManager
    sink: WarehouseSink | None
    sync_worker: PlatformSyncWorker | None
    idempotency: IdempotencyGuard
    audit_store: AdminAuditStore
    catalog_base: tuple[tuple[int, int], dict[str, list[dict[str, Any]]]] | None = None


def _build_warehouse_sink(rt: PortalStorageRuntime) -> WarehouseSink:
    dbx = get_databricks_warehouse_config()
    if dbx["server_hostname"] and dbx["http_path"] and dbx["access_token"]:
        return DatabricksSQLWarehouseSink(
            server_hostname=dbx["server_hostname"],
            http_path=dbx["http_path"],
            access_token=dbx["access_token"],
            catalog=dbx["catalog"],
            schema=dbx["schema"],
        )
    if get_environment() != "development":
        raise ConfigError("Portal sync requires a configured Databricks warehouse and credential.")
    sink = RedisDemoWarehouseSink(rt.redis, key_prefix="portal:demo-warehouse", tables=ALL_SNAPSHOT_TABLES)
    seed_key = "portal:demo-warehouse:initialized"
    if not rt.redis.get(seed_key):
        # The singleton worker seeds the demo warehouse before consuming its first event.
        with rt.redis.pipeline() as pipe:
            for table, rows in _build_seed_tables(include_demo=is_demo_mode()).items():
                if rows:
                    pipe.hset(f"portal:demo-warehouse:{table}", mapping={str(next(iter(row.values()))): json.dumps(row) for row in rows})
            pipe.set(seed_key, "1")
            pipe.execute()
    return sink


def get_runtime(snapshot_path_override: Optional[str] = None) -> PortalStorageRuntime:
    """Return the active storage runtime, lazily initializing RO DuckDB + Redis write-behind."""
    global _RUNTIME
    target_path = Path(snapshot_path_override or get_user_data_path()).resolve()
    with _RUNTIME_LOCK:
        if _RUNTIME is not None and _RUNTIME.snapshot_path == target_path:
            return _RUNTIME

        if _RUNTIME is not None:
            _RUNTIME.ro_db.close()
            _RUNTIME = None

        redis_url = get_redis_url()
        allow_mem = True if get_environment() == "development" and not redis_url else None
        redis_client = get_redis_client(redis_url, allow_in_memory_fallback=allow_mem)

        local_fixture = isinstance(redis_client, InMemoryRedisClient) and get_environment() == "development"
        seed_tables = _build_seed_tables(include_demo=is_demo_mode()) if local_fixture else {}
        if local_fixture and not target_path.exists():
            build_snapshot_db(target_path, seed_tables, _utc_iso(), generation=0)

        ro_db = ReadOnlyDuckDBManager(target_path if target_path.is_file() else None)
        outbox = WriteBehindStore(redis_client, stream_name=OUTBOX_STREAM, overlay_prefix="portal:overlay", epoch_key="portal:cache_epoch")
        sink = InMemoryWarehouseSink(initial_tables=seed_tables) if local_fixture else None
        sync_worker = _sync_worker(redis_client, outbox, sink) if sink is not None else None
        idempotency = IdempotencyGuard(redis_client, key_prefix="portal:idemp")
        audit_store = AdminAuditStore(outbox, db_manager=ro_db, table_name="admin_audit_log")
        _RUNTIME = PortalStorageRuntime(
            snapshot_path=target_path,
            redis=redis_client,
            outbox=outbox,
            ro_db=ro_db,
            sink=sink,
            sync_worker=sync_worker,
            idempotency=idempotency,
            audit_store=audit_store,
        )
        return _RUNTIME


def _sync_worker(redis: RedisClient, outbox: WriteBehindStore, sink: WarehouseSink) -> PlatformSyncWorker:
    return PlatformSyncWorker(
        redis_client=redis, outbox=outbox, sink=sink, stream_name=outbox.stream_name,
        dlq_stream=f"{outbox.stream_name}:dlq", group_name="portal-sync-workers", consumer_name="portal-sync-worker-1",
    )


def reset_connections() -> None:
    """Close RO DuckDB connections and clear the storage runtime (for test isolation)."""
    global _RUNTIME
    with _RUNTIME_LOCK:
        _MERGED_TABLE_CACHE.clear()
        if _RUNTIME is not None:
            _RUNTIME.ro_db.close()
            _RUNTIME = None


def check_readiness() -> bool:
    """Verify Redis ping and RO DuckDB snapshot health."""
    rt = get_runtime()
    if not rt.redis.ping():
        raise RuntimeError("Redis ping failed")
    if rt.ro_db.snapshot_path is None and rt.snapshot_path.is_file():
        rt.ro_db.swap_snapshot(rt.snapshot_path)
    rows = rt.ro_db.query("SELECT 1")
    if not rows or rows[0][0] != 1:
        raise RuntimeError("Read-only DuckDB readiness probe failed")
    if rt.catalog_base is None or rt.catalog_base[0] != rt.ro_db.snapshot_version:
        read_search_catalog()
    return True


def _reload_runtime_snapshot(rt: PortalStorageRuntime) -> bool:
    """Swap the RO DuckDB snapshot if present on disk and report whether a reload occurred."""
    if rt.snapshot_path.exists():
        rt.ro_db.swap_snapshot(rt.snapshot_path)
        return True
    return False


def read_table_merged(table: str) -> list[dict[str, Any]]:
    """Read a durable table by merging RO DuckDB baseline with Redis overlay."""
    pk_field = PORTAL_DURABLE_TABLES[table]
    rt = get_runtime()
    with _RUNTIME_LOCK:
        epoch = rt.outbox.get_cache_epoch()
        version = rt.ro_db.snapshot_version
        cached = _MERGED_TABLE_CACHE.get(table)
        if cached is not None and cached[0] == epoch and cached[1] == version:
            return [dict(row) for row in cached[2]]

    def _read() -> list[dict[str, Any]]:
        base_rows, gen = rt.ro_db.read_table_with_generation(table)
        return rt.outbox.read_merged(
            table,
            base_rows,
            pk_field,
            snapshot_generation=gen,
        )

    def _exhausted() -> Any:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Snapshot reload required; please retry.",
        )

    rows = run_with_snapshot_reload(
        _read,
        lambda: _reload_runtime_snapshot(rt),
        on_exhausted=_exhausted,
    )
    with _RUNTIME_LOCK:
        # A concurrent write must never stamp stale rows with a newer epoch.
        if rt is _RUNTIME and rt.ro_db.snapshot_version == version:
            _MERGED_TABLE_CACHE[table] = (epoch, version, [dict(row) for row in rows])
    return rows


def read_ro_table(table: str) -> list[dict[str, Any]]:
    """Read a static/reference table directly from the RO DuckDB snapshot."""
    rt = get_runtime()
    return rt.ro_db.read_table(table)


def write_upsert(
    table: str,
    row: Mapping[str, Any],
    *,
    actor: str = "",
    correlation_id: str = "",
) -> dict[str, Any]:
    """Write an upsert into Redis overlay + ``stream:pending_sync`` + ``cache_epoch``."""
    pk_field = PORTAL_DURABLE_TABLES[table]
    ordered = {pk_field: row[pk_field], **{k: v for k, v in row.items() if k != pk_field}}
    res = get_runtime().outbox.write_upsert(
        table,
        pk_field,
        ordered,
        actor=actor,
        correlation_id=correlation_id,
    )
    with _RUNTIME_LOCK:
        _MERGED_TABLE_CACHE.pop(table, None)
    return res


def write_delete(
    table: str,
    pk_value: Any,
    *,
    actor: str = "",
    correlation_id: str = "",
) -> dict[str, Any]:
    """Write a tombstone delete into Redis overlay + ``stream:pending_sync`` + ``cache_epoch``."""
    pk_field = PORTAL_DURABLE_TABLES[table]
    res = get_runtime().outbox.write_delete(
        table,
        pk_field,
        pk_value,
        actor=actor,
        correlation_id=correlation_id,
    )
    with _RUNTIME_LOCK:
        _MERGED_TABLE_CACHE.pop(table, None)
    return res


def drain_and_rebuild_snapshot(
    snapshot_path: Optional[str | Path] = None,
    tables: Optional[Sequence[str]] = None,
    *,
    force_snapshot: bool = True,
) -> dict[str, Any]:
    """Drain ``stream:pending_sync`` to warehouse and rebuild/swap the RO DuckDB snapshot."""
    rt = get_runtime()
    if rt.sync_worker is None:
        rt.sink = _build_warehouse_sink(rt)
        rt.sync_worker = _sync_worker(rt.redis, rt.outbox, rt.sink)
    drain_res = rt.sync_worker.drain_once(count=500)
    target = Path(snapshot_path or rt.snapshot_path)
    result = {"acked": drain_res.acked, "retried": drain_res.retried, "dlq": drain_res.dlq}
    if not force_snapshot and not drain_res.acked and target.is_file():
        return {**result, "generation": None}
    target_tables = list(tables or (ALL_SNAPSHOT_TABLES if get_environment() == "development" else tuple(PORTAL_DURABLE_TABLES)))
    rebuild_res = rt.sync_worker.rebuild_ro_snapshot(
        target,
        target_tables,
        duckdb_manager=rt.ro_db if target.resolve() == rt.snapshot_path else None,
    )
    with _RUNTIME_LOCK:
        _MERGED_TABLE_CACHE.clear()
    return {
        **result,
        "snapshot_path": rebuild_res.snapshot_path,
        "generation": rebuild_res.generation,
        "watermark_iso": rebuild_res.watermark_iso,
        "table_counts": rebuild_res.table_counts,
        "pruned_counts": rebuild_res.pruned_counts,
    }


def _group_set(groups: Sequence[str] | None) -> set[str]:
    return {g for g in (groups or []) if g} | {"SELECT_ALL_USERS"}


def _group_placeholders(groups: list[str]) -> tuple[str, list[Any]]:
    """Build parameterized SQL ``IN (?, ...)`` placeholders for a caller's group list."""
    clean = [g for g in groups if g]
    if not clean:
        clean = ["__no_group_match__"]
    ph = ", ".join(["?"] * len(clean))
    return ph, clean


@dataclass(frozen=True)
class SearchCatalog:
    workspaces: list[dict[str, Any]]
    dashboards: list[dict[str, Any]]
    permissions: dict[tuple[str, str], list[str]]
    preferences: list[dict[str, Any]]


def read_search_catalog() -> SearchCatalog:
    """Only reuse immutable snapshot rows. Recheck permissions and pins on each request."""
    rt = get_runtime()
    tables = ("portal_workspaces", "portal_dashboards", "portal_permissions", "portal_preferences")

    def read() -> SearchCatalog:
        with rt.ro_db.snapshot_read() as version:
            if rt.catalog_base is None or rt.catalog_base[0] != version:
                rt.catalog_base = (version, {t: rt.ro_db.read_table(t) for t in tables})
            base = rt.catalog_base[1]
        overlays = rt.outbox.read_overlays(tables, snapshot_generation=version[0])
        if rt.ro_db.snapshot_version != version:
            raise SnapshotOutOfDate("Portal catalog changed during the overlay read")
        workspaces, dashboards, permissions, preferences = (
            rt.outbox.merge_overlay(base[t], PORTAL_DURABLE_TABLES[t], overlays[t]) for t in tables
        )
        return SearchCatalog(workspaces, dashboards, _index_permissions(permissions), preferences)

    def exhausted():
        raise HTTPException(status_code=503, detail="Snapshot reload required; please retry.")

    return run_with_snapshot_reload(read, lambda: _reload_runtime_snapshot(rt), on_exhausted=exhausted)


def _index_permissions(perms: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    by_asset: dict[tuple[str, str], list[str]] = {}
    for p in perms:
        key = (str(p.get("asset_type") or ""), str(p.get("asset_id") or ""))
        principal = str(p.get("principal") or "")
        if principal:
            bucket = by_asset.setdefault(key, [])
            if principal not in bucket:
                bucket.append(principal)
    return by_asset


def list_authorized_workspaces(
    effective_groups: list[str],
    include_discoverable: bool = False,
    pinned_ids: Optional[set[str]] = None,
    *, catalog: SearchCatalog | None = None,
) -> list[dict[str, Any]]:
    """Return Power BI workspaces authorized for ``effective_groups`` (or discoverable)."""
    pinned = pinned_ids or set()
    caller = _group_set(effective_groups)
    workspaces = catalog.workspaces if catalog else read_table_merged("portal_workspaces")
    dashboards = catalog.dashboards if catalog else read_table_merged("portal_dashboards")
    by_asset = catalog.permissions if catalog else _index_permissions(read_table_merged("portal_permissions"))

    db_counts: dict[str, int] = {}
    for d in dashboards:
        wid = str(d.get("workspace_id") or "")
        db_counts[wid] = db_counts.get(wid, 0) + 1

    results: list[dict[str, Any]] = []
    for w in workspaces:
        ws_id = str(w["workspace_id"])
        req_groups = by_asset.get(("workspace", ws_id), [])
        matched = [g for g in req_groups if g in caller]
        has_access = bool(matched)
        is_disc = bool(w.get("is_discoverable", True))
        if not has_access and not (include_discoverable and is_disc):
            continue
        results.append(
            {
                "workspace_id": ws_id,
                "name": str(w.get("name") or ""),
                "description": str(w.get("description") or ""),
                "domain": str(w.get("domain") or ""),
                "steward_email": str(w.get("steward_email") or ""),
                "pbi_workspace_guid": str(w.get("pbi_workspace_guid") or "") if has_access else "",
                "workspace_url": str(w.get("workspace_url") or "") if has_access else "",
                "is_discoverable": is_disc,
                "sync_source": str(w.get("sync_source") or "curated"),
                "last_synced_at": w.get("last_synced_at"),
                "has_access": has_access,
                "access_status": "granted" if has_access else "discoverable",
                "granted_via": matched,
                "required_groups": req_groups if has_access else [],
                "dashboard_count": db_counts.get(ws_id, 0),
                "is_pinned": ws_id in pinned,
            }
        )

    results.sort(key=lambda item: (not item["has_access"], item["domain"], item["name"]))
    return results


def list_authorized_dashboards(
    effective_groups: list[str],
    include_discoverable: bool = False,
    workspace_id: Optional[str] = None,
    pinned_ids: Optional[set[str]] = None,
    *, catalog: SearchCatalog | None = None,
) -> list[dict[str, Any]]:
    """Return Power BI dashboards authorized for ``effective_groups`` (or discoverable)."""
    pinned = pinned_ids or set()
    caller = _group_set(effective_groups)
    workspaces = catalog.workspaces if catalog else read_table_merged("portal_workspaces")
    dashboards = catalog.dashboards if catalog else read_table_merged("portal_dashboards")
    by_asset = catalog.permissions if catalog else _index_permissions(read_table_merged("portal_permissions"))
    workspace_by_id = {str(w["workspace_id"]): w for w in workspaces}

    results: list[dict[str, Any]] = []
    for d in dashboards:
        db_id = str(d["dashboard_id"])
        ws_id = str(d.get("workspace_id") or "")
        if workspace_id and ws_id != workspace_id:
            continue
        req_groups = by_asset.get(("dashboard", db_id), [])
        matched = [g for g in req_groups if g in caller]
        has_access = bool(matched)
        is_disc = bool(d.get("is_discoverable", True))
        if not has_access and not (include_discoverable and is_disc):
            continue
        ws = workspace_by_id.get(ws_id)
        results.append(
            {
                "dashboard_id": db_id,
                "workspace_id": ws_id,
                "workspace_name": str(ws["name"]) if ws else None,
                "name": str(d.get("name") or ""),
                "description": str(d.get("description") or ""),
                "report_type": str(d.get("report_type") or "Report"),
                "pbi_report_guid": str(d.get("pbi_report_guid") or "") if has_access else "",
                "embed_or_deep_url": str(d.get("embed_or_deep_url") or "") if has_access else "",
                "domain": str(d.get("domain") or ""),
                "steward_email": str(d.get("steward_email") or ""),
                "refresh_cadence": str(d.get("refresh_cadence") or ""),
                "last_refreshed_at": d.get("last_refreshed_at"),
                "is_featured": bool(d.get("is_featured", False)),
                "is_discoverable": is_disc,
                "linked_tables": _parse_json_list(d.get("linked_tables")) if has_access else [],
                "tags": _parse_json_list(d.get("tags")),
                "has_access": has_access,
                "access_status": "granted" if has_access else "discoverable",
                "granted_via": matched,
                "required_groups": req_groups if has_access else [],
                "is_pinned": db_id in pinned,
            }
        )

    results.sort(key=lambda item: (not item["has_access"], not item["is_featured"], item["name"]))
    return results


def list_announcements_for_groups(effective_groups: list[str]) -> list[dict[str, Any]]:
    """Return active portal announcements whose ``target_groups`` intersect ``effective_groups``."""
    group_set = _group_set(effective_groups)
    rows = read_table_merged("portal_announcements")
    out: list[dict[str, Any]] = []
    for r in rows:
        if not bool(r.get("is_active", True)):
            continue
        targets = _parse_json_list(r.get("target_groups")) or ["SELECT_ALL_USERS"]
        if not group_set.isdisjoint(targets):
            out.append(
                {
                    "announcement_id": str(r["announcement_id"]),
                    "title": str(r.get("title") or ""),
                    "body": str(r.get("body") or ""),
                    "category": str(r.get("category") or "notice"),
                    "target_groups": targets,
                    "is_active": bool(r.get("is_active", True)),
                    "created_by": str(r.get("created_by") or ""),
                    "created_at": str(r.get("created_at") or ""),
                }
            )
    out.sort(key=lambda a: a["created_at"], reverse=True)
    return out


def get_user_preferences(user_oid: str, *, catalog: SearchCatalog | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(pinned_items, recent_items)`` for ``user_oid``, capping recents at 15."""
    preferences = catalog.preferences if catalog else read_table_merged("portal_preferences")
    rows = [r for r in preferences if r.get("user_oid") == user_oid]
    rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    pins, recents = [], []
    for r in rows:
        item = {
            "asset_type": str(r["asset_type"]),
            "asset_id": str(r["asset_id"]),
            "pref_type": str(r["pref_type"]),
            "updated_at": r.get("updated_at"),
        }
        if item["pref_type"] == "pin":
            pins.append(item)
        elif item["pref_type"] == "recent":
            recents.append(item)
    return pins, recents[:15]


def upsert_preference(user_oid: str, asset_type: str, asset_id: str, pref_type: str) -> None:
    """Insert or refresh a user's pin or recent-item preference via Redis write-behind."""
    now_iso = _utc_iso()
    pref_id = f"{user_oid}:{asset_type}:{asset_id}:{pref_type}"
    write_upsert(
        "portal_preferences",
        {
            "pref_id": pref_id,
            "user_oid": user_oid,
            "asset_type": asset_type,
            "asset_id": asset_id,
            "pref_type": pref_type,
            "updated_at": now_iso,
        },
        actor=user_oid,
    )


def delete_preference(user_oid: str, asset_type: str, asset_id: str, pref_type: str) -> None:
    """Remove a specific pin or recent-item entry for ``user_oid``."""
    pref_id = f"{user_oid}:{asset_type}:{asset_id}:{pref_type}"
    write_delete("portal_preferences", pref_id, actor=user_oid)


def _user_has_asset_grant(
    asset_type: str,
    asset_id: str,
    effective_groups: Optional[list[str]],
) -> bool:
    caller = _group_set(effective_groups)
    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == asset_type and p.get("asset_id") == asset_id:
            if str(p.get("principal") or "") in caller:
                return True
    return False


def is_portal_asset_visible(
    asset_type: str,
    asset_id: str,
    effective_groups: list[str],
    *,
    allow_discoverable: bool = True,
) -> bool:
    """Return True if a workspace or dashboard exists and is granted (or discoverable) for the caller."""
    if asset_type not in {"workspace", "dashboard"}:
        return False
    if asset_type == "workspace":
        row = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == asset_id), None)
    else:
        row = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == asset_id), None)
    if not row:
        return False
    if allow_discoverable and bool(row.get("is_discoverable")):
        return True
    return _user_has_asset_grant(asset_type, asset_id, effective_groups)


def create_access_request(
    user_oid: str,
    user_email: str,
    user_name: str,
    asset_type: str,
    asset_id: str,
    justification: str,
    effective_groups: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Create a pending access request for a discoverable (or already-authorized) asset."""
    if asset_type == "workspace":
        row = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == asset_id), None)
    else:
        row = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == asset_id), None)
    if not row or (not bool(row.get("is_discoverable")) and not _user_has_asset_grant(asset_type, asset_id, effective_groups)):
        raise ValueError(f"Asset '{asset_type}:{asset_id}' not found.")

    req_id = f"req-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    record = {
        "request_id": req_id,
        "user_oid": user_oid,
        "user_email": user_email,
        "user_name": user_name,
        "asset_type": asset_type,
        "asset_id": asset_id,
        "asset_name": str(row.get("name") or ""),
        "steward_email": str(row.get("steward_email") or ""),
        "justification": justification,
        "status": "pending",
        "created_at": now_iso,
        "resolved_at": None,
        "resolved_by": None,
    }
    write_upsert("access_requests", record, actor=user_email)
    return dict(record)


def list_access_requests(user_oid: Optional[str] = None) -> list[dict[str, Any]]:
    """Return access requests ordered newest first, optionally filtered to a single ``user_oid``."""
    rows = read_table_merged("access_requests")
    if user_oid:
        rows = [r for r in rows if r.get("user_oid") == user_oid]
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return [dict(r) for r in rows]


def resolve_access_request(
    request_id: str, status_val: str, actor_email: str, grant_group: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Approve or reject an access request and optionally grant a security group ``VIEW`` access."""
    existing = next((r for r in read_table_merged("access_requests") if r.get("request_id") == request_id), None)
    if not existing:
        return None
    now_iso = _utc_iso()
    updated = {
        **existing,
        "status": status_val,
        "resolved_at": now_iso,
        "resolved_by": actor_email,
    }
    write_upsert("access_requests", updated, actor=actor_email)
    if status_val == "approved" and grant_group and grant_group.strip():
        grp = grant_group.strip()
        asset_type = str(existing["asset_type"])
        asset_id = str(existing["asset_id"])
        perm_id = f"{asset_type}:{asset_id}:{grp}"
        write_upsert(
            "portal_permissions",
            {
                "perm_id": perm_id,
                "asset_type": asset_type,
                "asset_id": asset_id,
                "principal": grp,
                "privilege": "VIEW",
            },
            actor=actor_email,
        )
    return updated


def upsert_workspace(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a curated Power BI workspace and replace its permission principals."""
    now_iso = _utc_iso()
    ws_id = payload.get("workspace_id") or f"ws-{uuid.uuid4().hex[:8]}"
    guid = payload.get("pbi_workspace_guid") or str(uuid.uuid4())
    groups = payload.get("groups") or ["SELECT_ALL_USERS"]

    existing = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == ws_id), None)
    created_at = str(existing["created_at"]) if existing and existing.get("created_at") else now_iso

    write_upsert(
        "portal_workspaces",
        {
            "workspace_id": ws_id,
            "name": payload["name"],
            "description": payload["description"],
            "domain": payload["domain"],
            "steward_email": payload["steward_email"],
            "pbi_workspace_guid": guid,
            "workspace_url": payload["workspace_url"],
            "is_discoverable": bool(payload.get("is_discoverable", True)),
            "sync_source": "curated",
            "last_synced_at": now_iso,
            "created_at": created_at,
            "updated_at": now_iso,
        },
    )

    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == "workspace" and p.get("asset_id") == ws_id:
            write_delete("portal_permissions", p["perm_id"])
    for grp in dict.fromkeys(g.strip() for g in groups if g.strip()):
        write_upsert(
            "portal_permissions",
            {
                "perm_id": f"workspace:{ws_id}:{grp}",
                "asset_type": "workspace",
                "asset_id": ws_id,
                "principal": grp,
                "privilege": "VIEW",
            },
        )

    for w in list_authorized_workspaces(groups or ["SELECT_ALL_USERS"], include_discoverable=True):
        if w["workspace_id"] == ws_id:
            return w
    return {"workspace_id": ws_id, **payload}


def delete_workspace(workspace_id: str) -> bool:
    """Delete a workspace and cascade-delete its child dashboards and ACL permissions."""
    existing = next((w for w in read_table_merged("portal_workspaces") if w.get("workspace_id") == workspace_id), None)
    if not existing:
        return False

    dash_ids = [
        str(d["dashboard_id"])
        for d in read_table_merged("portal_dashboards")
        if d.get("workspace_id") == workspace_id
    ]
    for p in read_table_merged("portal_permissions"):
        if (p.get("asset_type") == "workspace" and p.get("asset_id") == workspace_id) or (
            p.get("asset_type") == "dashboard" and p.get("asset_id") in dash_ids
        ):
            write_delete("portal_permissions", p["perm_id"])
    for did in dash_ids:
        write_delete("portal_dashboards", did)
    write_delete("portal_workspaces", workspace_id)
    return True


def upsert_dashboard(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update a curated Power BI dashboard/report and its ACL permissions."""
    now_iso = _utc_iso()
    db_id = payload.get("dashboard_id") or f"db-{uuid.uuid4().hex[:8]}"
    guid = payload.get("pbi_report_guid") or str(uuid.uuid4())
    ws_id = payload["workspace_id"]

    ws_exists = any(w.get("workspace_id") == ws_id for w in read_table_merged("portal_workspaces"))
    if not ws_exists:
        raise ValueError(f"Workspace '{ws_id}' does not exist.")

    groups = list(payload.get("groups") or [])
    if not groups:
        groups = [
            str(p["principal"])
            for p in read_table_merged("portal_permissions")
            if p.get("asset_type") == "workspace" and p.get("asset_id") == ws_id
        ] or ["SELECT_ALL_USERS"]

    existing = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == db_id), None)
    created_at = str(existing["created_at"]) if existing and existing.get("created_at") else now_iso

    write_upsert(
        "portal_dashboards",
        {
            "dashboard_id": db_id,
            "workspace_id": ws_id,
            "name": payload["name"],
            "description": payload["description"],
            "report_type": payload.get("report_type", "Report"),
            "pbi_report_guid": guid,
            "embed_or_deep_url": payload["embed_or_deep_url"],
            "domain": payload["domain"],
            "steward_email": payload["steward_email"],
            "refresh_cadence": payload.get("refresh_cadence", "Daily · 05:00 UTC"),
            "last_refreshed_at": now_iso,
            "is_featured": bool(payload.get("is_featured", False)),
            "is_discoverable": bool(payload.get("is_discoverable", True)),
            "linked_tables": json.dumps(payload.get("linked_tables") or []),
            "tags": json.dumps(payload.get("tags") or []),
            "created_at": created_at,
            "updated_at": now_iso,
        },
    )

    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == "dashboard" and p.get("asset_id") == db_id:
            write_delete("portal_permissions", p["perm_id"])
    for grp in dict.fromkeys(g.strip() for g in groups if g.strip()):
        write_upsert(
            "portal_permissions",
            {
                "perm_id": f"dashboard:{db_id}:{grp}",
                "asset_type": "dashboard",
                "asset_id": db_id,
                "principal": grp,
                "privilege": "VIEW",
            },
        )

    for d in list_authorized_dashboards(groups or ["SELECT_ALL_USERS"], include_discoverable=True):
        if d["dashboard_id"] == db_id:
            return d
    return {"dashboard_id": db_id, **payload}


def delete_dashboard(dashboard_id: str) -> bool:
    """Delete a dashboard and its associated ACL entries. Returns False if not found."""
    existing = next((d for d in read_table_merged("portal_dashboards") if d.get("dashboard_id") == dashboard_id), None)
    if not existing:
        return False
    for p in read_table_merged("portal_permissions"):
        if p.get("asset_type") == "dashboard" and p.get("asset_id") == dashboard_id:
            write_delete("portal_permissions", p["perm_id"])
    write_delete("portal_dashboards", dashboard_id)
    return True


def create_announcement(
    title: str, body: str, category: str, target_groups: list[str], actor_email: str
) -> dict[str, Any]:
    """Persist and return a newly published active portal announcement."""
    ann_id = f"ann-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    targets = target_groups or ["SELECT_ALL_USERS"]
    write_upsert(
        "portal_announcements",
        {
            "announcement_id": ann_id,
            "title": title,
            "body": body,
            "category": category,
            "target_groups": json.dumps(targets),
            "is_active": True,
            "created_by": actor_email,
            "created_at": now_iso,
        },
        actor=actor_email,
    )
    return {
        "announcement_id": ann_id,
        "title": title,
        "body": body,
        "category": category,
        "target_groups": targets,
        "is_active": True,
        "created_by": actor_email,
        "created_at": now_iso,
    }


def delete_announcement(announcement_id: str) -> bool:
    """Delete an announcement by ID. Returns True if deleted, False if not found."""
    existing = next(
        (a for a in read_table_merged("portal_announcements") if a.get("announcement_id") == announcement_id),
        None,
    )
    if not existing:
        return False
    write_delete("portal_announcements", announcement_id)
    return True


def list_all_known_groups() -> list[str]:
    """Return sorted distinct security group names from defaults and ``portal_permissions``."""
    base = {
        "finance_group",
        "research_group",
        "hr_group",
        "it_group",
        "admin_group",
        "mock_admin_group",
        "all_employees",
        "SELECT_ALL_USERS",
    }
    for p in read_table_merged("portal_permissions"):
        if p.get("principal"):
            base.add(str(p["principal"]))
    return sorted(base)


def shared_theme_preferences(
    user_oid: str, *, fallback: ThemePreferences | None = None,
) -> ThemePreferences | None:
    tenant = get_tenant_id()
    demo = is_mock_auth_enabled()
    if not user_oid or (not tenant and not demo):
        return fallback
    return SharedThemePreferences(
        get_runtime().redis, tenant_id=tenant, principal_id=user_oid, demo=demo, fallback=fallback,
    )


def get_user_theme_mode(user_oid: str) -> Optional[str]:
    """Return the persisted ``theme_mode`` for ``user_oid``, or ``None``."""
    shared = shared_theme_preferences(user_oid)
    if shared is not None and (mode := shared.load()) is not None:
        return mode
    return get_legacy_user_theme_mode(user_oid)


def get_legacy_user_theme_mode(user_oid: str) -> str | None:
    rt = get_runtime()

    def _read() -> str | None:
        rows, generation = rt.ro_db.read_row_with_generation("user_settings", "user_oid", user_oid)
        merged = rt.outbox.read_merged(
            "user_settings", rows, "user_oid", snapshot_generation=generation, pk_value=user_oid,
        )
        return merged[0].get("theme_mode") if merged else None

    return run_with_snapshot_reload(
        _read,
        lambda: _reload_runtime_snapshot(rt),
        on_exhausted=lambda: None,
    )


def set_user_theme_mode(user_oid: str, theme_mode: str) -> str:
    """Persist ``theme_mode`` for ``user_oid`` via Redis write-behind and return normalized mode."""
    normalized = theme_mode.strip().lower()
    if normalized not in {"system", "light", "dark"}:
        raise ValueError("theme_mode must be 'system', 'light', or 'dark'.")
    now_iso = _utc_iso()
    write_upsert(
        "user_settings",
        {
            "user_oid": user_oid,
            "theme_mode": normalized,
            "updated_at": now_iso,
        },
        actor=user_oid,
    )
    if (shared := shared_theme_preferences(user_oid)) is not None:
        shared.save(normalized)
    return normalized


def get_pending_sync_depth() -> int:
    """Return pending write-behind stream depth in ``stream:pending_sync``."""
    rt = get_runtime()
    return int(rt.redis.xlen(rt.outbox.stream_name))


def get_portal_status_metrics() -> dict[str, Any]:
    """Return operational metrics and latest sync timestamp for ``GET /api/v1/admin/status``."""
    rt = get_runtime()
    check_readiness()
    workspaces = read_table_merged("portal_workspaces")
    dashboards = read_table_merged("portal_dashboards")
    access_reqs = read_table_merged("access_requests")
    brands = read_table_merged("brand_profiles")

    pending_reqs = sum(1 for r in access_reqs if r.get("status") == "pending")
    sync_times = [str(w["last_synced_at"]) for w in workspaces if w.get("last_synced_at")]
    active_brands = [b for b in brands if b.get("is_active")]
    active_brands.sort(key=lambda b: int(b["version"]), reverse=True)

    return {
        "last_successful_sync_at": max(sync_times) if sync_times else None,
        "metrics": {
            "workspaces_count": len(workspaces),
            "dashboards_count": len(dashboards),
            "pending_access_requests": pending_reqs,
            "pending_sync_queue": get_pending_sync_depth(),
            "cache_epoch": rt.outbox.get_cache_epoch(),
            "active_brand_version": int(active_brands[0]["version"]) if active_brands else 1,
        },
    }


__all__ = [
    "ALL_SNAPSHOT_TABLES",
    "DEFAULT_COMPANY_NAME",
    "DEFAULT_LOGO_ALT_EN",
    "DEFAULT_LOGO_ALT_FR",
    "DEFAULT_LOGO_URL",
    "DEFAULT_THEME_MODE",
    "DEMO_UC_TABLES",
    "PORTAL_DURABLE_TABLES",
    "PortalStorageRuntime",
    "_group_placeholders",
    "_utc_iso",
    "_utc_now",
    "check_readiness",
    "create_access_request",
    "create_announcement",
    "delete_announcement",
    "delete_dashboard",
    "delete_preference",
    "delete_workspace",
    "drain_and_rebuild_snapshot",
    "get_pending_sync_depth",
    "get_portal_status_metrics",
    "get_runtime",
    "get_user_preferences",
    "get_user_theme_mode",
    "is_portal_asset_visible",
    "list_access_requests",
    "list_all_known_groups",
    "list_announcements_for_groups",
    "list_authorized_dashboards",
    "list_authorized_workspaces",
    "read_ro_table",
    "read_table_merged",
    "reset_connections",
    "resolve_access_request",
    "set_user_theme_mode",
    "upsert_dashboard",
    "upsert_preference",
    "upsert_workspace",
    "write_delete",
    "write_upsert",
]

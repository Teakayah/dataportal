"""Utilization analytics, telemetry logging, and Redis write-behind Databricks sync."""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from src.db import (
    _utc_iso,
    get_pending_sync_depth,
    read_table_merged,
    write_upsert,
)


def _parse_ts(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    text = str(raw or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def record_event(
    user_oid: str,
    user_email: str,
    department: str,
    user_groups: list[str],
    event_type: str,
    asset_type: Optional[str] = None,
    asset_id: Optional[str] = None,
    query_text: Optional[str] = None,
    results_count: Optional[int] = None,
) -> str:
    """Persist a portal telemetry event via Redis write-behind."""
    event_id = str(uuid.uuid4())
    now_iso = _utc_iso()
    write_upsert(
        "portal_events",
        {
            "event_id": event_id,
            "user_oid": user_oid,
            "user_email": user_email,
            "department": department,
            "user_groups": json.dumps(user_groups),
            "event_type": event_type,
            "asset_type": asset_type,
            "asset_id": asset_id,
            "query_text": query_text,
            "results_count": results_count,
            "timestamp": now_iso,
        },
        actor=user_email,
    )
    return event_id


def _partition_events_by_window(
    all_events: list[dict[str, Any]],
    now: datetime,
    days: int,
) -> tuple[set[str], set[str], set[str], list[tuple[dict[str, Any], datetime]], dict[str, dict[str, Any]]]:
    """Bucket parsed events into DAU/WAU/MAU sets, window events, and 14-day daily totals."""
    cutoff = now - timedelta(days=days)
    dau_cutoff = now - timedelta(days=1)
    wau_cutoff = now - timedelta(days=7)
    trend_cutoff = now - timedelta(days=14)

    window_events: list[tuple[dict[str, Any], datetime]] = []
    dau_users: set[str] = set()
    wau_users: set[str] = set()
    mau_users: set[str] = set()
    daily_map: dict[str, dict[str, Any]] = {}

    for ev in all_events:
        try:
            ts = _parse_ts(ev.get("timestamp"))
        except Exception:
            continue
        uid = str(ev.get("user_oid") or "")
        if ts >= dau_cutoff:
            dau_users.add(uid)
        if ts >= wau_cutoff:
            wau_users.add(uid)
        if ts >= cutoff:
            mau_users.add(uid)
            window_events.append((ev, ts))
        if ts >= trend_cutoff:
            day_str = ts.date().isoformat()
            et = str(ev.get("event_type") or "")
            db = daily_map.setdefault(day_str, {"day": day_str, "total_events": 0, "pbi_opens": 0, "dd_handoffs": 0})
            db["total_events"] += 1
            if et in ("dashboard_open", "workspace_open"):
                db["pbi_opens"] += 1
            elif et == "dictionary_handoff":
                db["dd_handoffs"] += 1

    return dau_users, wau_users, mau_users, window_events, daily_map


def _record_search_stat(
    query_stats: dict[str, dict[str, Any]],
    ev: dict[str, Any],
    ts: datetime,
    dept: str,
) -> tuple[int, int]:
    """Track search totals and zero-result gaps; return ``(total_inc, zero_inc)``."""
    count = ev.get("results_count")
    if count is None:
        return 0, 0
    failed = int(count) == 0
    phrase = " ".join(str(ev.get("query_text") or "").split())
    if phrase:
        bucket = query_stats.setdefault(
            phrase.casefold(),
            {"query": phrase, "search_count": 0, "total_searches": 0, "last_seen": None, "department": dept},
        )
        bucket["total_searches"] += 1
        if failed:
            bucket["search_count"] += 1
            if bucket["last_seen"] is None or ts > bucket["last_seen"]:
                bucket.update(query=phrase, last_seen=ts, department=dept)
    return 1, int(failed)


def _record_asset_open(
    asset_stats: dict[str, dict[str, Any]],
    ev: dict[str, Any],
    uid: str,
    dashboards_by_id: dict[str, dict[str, Any]],
    workspaces_by_id: dict[str, dict[str, Any]],
) -> None:
    """Accumulate per-asset open counts and unique users."""
    aid = ev.get("asset_id")
    if not aid:
        return
    aid_str = str(aid)
    meta = dashboards_by_id.get(aid_str) or workspaces_by_id.get(aid_str) or {}
    ab = asset_stats.setdefault(
        aid_str,
        {
            "asset_id": aid_str,
            "asset_name": str(meta.get("name") or aid_str),
            "asset_type": str(ev.get("asset_type") or "dashboard"),
            "domain": str(meta.get("domain") or "Unity Catalog"),
            "opens": 0,
            "users": set(),
        },
    )
    ab["opens"] += 1
    ab["users"].add(uid)


def _aggregate_window_events(
    window_events: list[tuple[dict[str, Any], datetime]],
    dashboards_by_id: dict[str, dict[str, Any]],
    workspaces_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate department, asset, and search stats across the active window."""
    pbi_opens = 0
    dd_handoffs = 0
    total_searches = 0
    zero_searches = 0
    by_dept: dict[str, dict[str, Any]] = {}
    asset_stats: dict[str, dict[str, Any]] = {}
    query_stats: dict[str, dict[str, Any]] = {}

    for ev, ts in window_events:
        et = str(ev.get("event_type") or "")
        dept = str(ev.get("department") or "General")
        uid = str(ev.get("user_oid") or "")
        dept_bucket = by_dept.setdefault(
            dept,
            {"department": dept, "events": 0, "users": set(), "pbi_opens": 0, "dd_handoffs": 0},
        )
        dept_bucket["events"] += 1
        dept_bucket["users"].add(uid)

        if et in ("dashboard_open", "workspace_open"):
            pbi_opens += 1
            dept_bucket["pbi_opens"] += 1
            _record_asset_open(asset_stats, ev, uid, dashboards_by_id, workspaces_by_id)
        elif et == "dictionary_handoff":
            dd_handoffs += 1
            dept_bucket["dd_handoffs"] += 1
            _record_asset_open(asset_stats, ev, uid, dashboards_by_id, workspaces_by_id)
        elif et == "search":
            t_inc, z_inc = _record_search_stat(query_stats, ev, ts, dept)
            total_searches += t_inc
            zero_searches += z_inc

    return {
        "pbi_opens": pbi_opens,
        "dd_handoffs": dd_handoffs,
        "total_searches": total_searches,
        "zero_searches": zero_searches,
        "by_dept": by_dept,
        "asset_stats": asset_stats,
        "query_stats": query_stats,
    }


def get_utilization_insights(days: int = 30) -> dict[str, Any]:
    """Compute portal adoption metrics, department breakdowns, top assets, and search gaps."""
    now = datetime.now(timezone.utc)
    all_events = read_table_merged("portal_events")
    dau_users, wau_users, mau_users, window_events, daily_map = _partition_events_by_window(
        all_events, now, days
    )
    dashboards_by_id = {str(d["dashboard_id"]): d for d in read_table_merged("portal_dashboards")}
    workspaces_by_id = {str(w["workspace_id"]): w for w in read_table_merged("portal_workspaces")}
    agg = _aggregate_window_events(window_events, dashboards_by_id, workspaces_by_id)

    total_searches = agg["total_searches"]
    zero_searches = agg["zero_searches"]
    pending_reqs = sum(1 for r in read_table_merged("access_requests") if r.get("status") == "pending")
    pending_sync_count = get_pending_sync_depth()
    zero_rate = round((zero_searches / total_searches) * 100, 1) if total_searches else 0.0

    dept_list = sorted(
        (
            {
                "department": b["department"],
                "events": b["events"],
                "active_users": len(b["users"]),
                "pbi_opens": b["pbi_opens"],
                "dd_handoffs": b["dd_handoffs"],
            }
            for b in agg["by_dept"].values()
        ),
        key=lambda x: x["events"],
        reverse=True,
    )
    top_assets = sorted(
        (
            {
                "asset_id": a["asset_id"],
                "asset_name": a["asset_name"],
                "asset_type": a["asset_type"],
                "domain": a["domain"],
                "opens": a["opens"],
                "unique_users": len(a["users"]),
            }
            for a in agg["asset_stats"].values()
        ),
        key=lambda x: x["opens"],
        reverse=True,
    )[:10]
    zero_list = sorted(
        (
            {
                "query": z["query"],
                "search_count": z["search_count"],
                "total_searches": z["total_searches"],
                "last_seen": z["last_seen"].isoformat(),
                "department": z["department"],
            }
            for z in agg["query_stats"].values()
            if z["last_seen"] is not None
        ),
        key=lambda x: (x["search_count"], x["last_seen"]),
        reverse=True,
    )[:15]
    daily_trend = sorted(daily_map.values(), key=lambda x: x["day"])

    return {
        "window_days": days,
        "summary": {
            "dau": len(dau_users),
            "wau": len(wau_users),
            "mau": len(mau_users),
            "total_events": len(window_events),
            "pbi_opens": agg["pbi_opens"],
            "dictionary_handoffs": agg["dd_handoffs"],
            "total_searches": total_searches,
            "zero_result_searches": zero_searches,
            "zero_result_rate_pct": zero_rate,
            "pending_access_requests": pending_reqs,
            "pending_databricks_sync": pending_sync_count,
        },
        "by_department": dept_list,
        "top_assets": top_assets,
        "zero_result_queries": zero_list,
        "daily_trend": daily_trend,
    }


def enqueue_databricks_utilization_sync(actor_email: str) -> dict[str, Any]:
    """Queue current 30-day utilization snapshot via Redis write-behind ``stream:pending_sync``."""
    insights = get_utilization_insights(days=30)
    sync_id = f"util-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    write_upsert(
        "portal_utilization_snapshots",
        {
            "sync_id": sync_id,
            "entity_type": "portal_utilization_snapshot",
            "entity_id": now_iso[:10],
            "payload_json": json.dumps(insights),
            "status": "pending",
            "created_at": now_iso,
            "created_by": actor_email,
        },
        actor=actor_email,
    )
    return {
        "sync_id": sync_id,
        "status": "pending",
        "queued_at": now_iso,
        "pending_queue_depth": get_pending_sync_depth(),
        "target_table": "data_governance.dictionary_cache.portal_utilization_events",
    }


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: Any) -> Any:
    """Prefix string values starting with spreadsheet formula characters to prevent CSV injection."""
    if isinstance(value, str) and (
        value.startswith(_CSV_FORMULA_PREFIXES)
        or value.lstrip().startswith(_CSV_FORMULA_PREFIXES)
    ):
        return f"'{value}"
    return value


def export_events_csv(days: int = 30) -> str:
    """Serialize ``portal_events`` over the past ``days`` into an RFC 4180 CSV string."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    filtered: list[tuple[datetime, dict[str, Any]]] = []
    for ev in read_table_merged("portal_events"):
        try:
            ts = _parse_ts(ev.get("timestamp"))
        except Exception:
            continue
        if ts >= cutoff:
            filtered.append((ts, ev))
    filtered.sort(key=lambda pair: pair[0], reverse=True)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["event_id", "user_oid", "user_email", "department", "event_type", "asset_type", "asset_id", "query_text", "results_count", "timestamp"]
    )
    for _ts, ev in filtered:
        row = [
            ev.get("event_id"),
            ev.get("user_oid"),
            ev.get("user_email"),
            ev.get("department"),
            ev.get("event_type"),
            ev.get("asset_type"),
            ev.get("asset_id"),
            ev.get("query_text"),
            ev.get("results_count"),
            ev.get("timestamp"),
        ]
        writer.writerow([_sanitize_csv_cell(col) for col in row])
    return buf.getvalue()

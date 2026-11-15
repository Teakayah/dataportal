"""Utilization analytics, telemetry logging, and Databricks/DuckDB export sync."""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from src.db import _DB_LOCK, _utc_iso, get_connection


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
    """Persist a portal telemetry event into ``user_data.portal_events``.

    Returns:
        Generated UUID string ``event_id`` for the recorded row.
    """
    conn = get_connection()
    event_id = str(uuid.uuid4())
    # DuckDB TIMESTAMP columns store naive UTC timestamps; strip tzinfo after converting to UTC.
    ts = datetime.now(timezone.utc).replace(tzinfo=None)
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.portal_events
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                event_id,
                user_oid,
                user_email,
                department,
                json.dumps(user_groups),
                event_type,
                asset_type,
                asset_id,
                query_text,
                results_count,
                ts,
            ],
        )
    return event_id


def get_utilization_insights(days: int = 30) -> dict[str, Any]:
    """Compute portal adoption metrics, department breakdowns, top assets, and search gaps.

    Args:
        days: Rolling lookback window in days (1–365) for MAU, department stats, top assets,
            and zero-result search queries. DAU/WAU always use 1-day/7-day windows, and
            ``daily_trend`` covers the trailing 14 days.

    Returns:
        Dictionary containing ``window_days``, ``summary``, ``by_department``, ``top_assets``,
        ``zero_result_queries``, and ``daily_trend``.
    """
    conn = get_connection()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(tzinfo=None)
    dau_cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).replace(tzinfo=None)
    wau_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).replace(tzinfo=None)

    with _DB_LOCK:
        dau = conn.execute(
            "SELECT COUNT(DISTINCT user_oid) FROM user_data.portal_events WHERE timestamp >= ?",
            [dau_cutoff],
        ).fetchone()[0]
        wau = conn.execute(
            "SELECT COUNT(DISTINCT user_oid) FROM user_data.portal_events WHERE timestamp >= ?",
            [wau_cutoff],
        ).fetchone()[0]
        mau = conn.execute(
            "SELECT COUNT(DISTINCT user_oid) FROM user_data.portal_events WHERE timestamp >= ?",
            [cutoff],
        ).fetchone()[0]

        counts = conn.execute(
            """
            SELECT
                COUNT(*) AS total_events,
                SUM(CASE WHEN event_type IN ('dashboard_open', 'workspace_open') THEN 1 ELSE 0 END) AS pbi_opens,
                SUM(CASE WHEN event_type = 'dictionary_handoff' THEN 1 ELSE 0 END) AS dd_handoffs,
                SUM(CASE WHEN event_type = 'search' THEN 1 ELSE 0 END) AS total_searches,
                SUM(CASE WHEN event_type = 'search' AND COALESCE(results_count, 0) = 0 THEN 1 ELSE 0 END) AS zero_searches
            FROM user_data.portal_events
            WHERE timestamp >= ?
            """,
            [cutoff],
        ).fetchone()

        pending_reqs = conn.execute(
            "SELECT COUNT(*) FROM user_data.access_requests WHERE status = 'pending'"
        ).fetchone()[0]

        dept_rows = conn.execute(
            """
            SELECT
                department,
                COUNT(*) AS events,
                COUNT(DISTINCT user_oid) AS active_users,
                SUM(CASE WHEN event_type IN ('dashboard_open', 'workspace_open') THEN 1 ELSE 0 END) AS pbi_opens,
                SUM(CASE WHEN event_type = 'dictionary_handoff' THEN 1 ELSE 0 END) AS dd_handoffs
            FROM user_data.portal_events
            WHERE timestamp >= ?
            GROUP BY department
            ORDER BY events DESC
            """,
            [cutoff],
        ).fetchall()

        top_assets_rows = conn.execute(
            """
            SELECT
                e.asset_id,
                COALESCE(d.name, w.name, e.asset_id) AS asset_name,
                COALESCE(e.asset_type, 'dashboard') AS asset_type,
                COALESCE(d.domain, w.domain, 'Unity Catalog') AS asset_domain,
                COUNT(*) AS opens,
                COUNT(DISTINCT e.user_oid) AS unique_users
            FROM user_data.portal_events e
            LEFT JOIN user_data.portal_dashboards d ON e.asset_id = d.dashboard_id
            LEFT JOIN user_data.portal_workspaces w ON e.asset_id = w.workspace_id
            WHERE e.timestamp >= ?
              AND e.asset_id IS NOT NULL
              AND e.event_type IN ('dashboard_open', 'workspace_open', 'dictionary_handoff')
            GROUP BY 1, 2, 3, 4
            ORDER BY opens DESC
            LIMIT 10
            """,
            [cutoff],
        ).fetchall()

        zero_rows = conn.execute(
            """
            SELECT
                query_text,
                COUNT(*) AS search_count,
                MAX(timestamp) AS last_seen,
                MIN(department) AS sample_department
            FROM user_data.portal_events
            WHERE timestamp >= ?
              AND event_type = 'search'
              AND COALESCE(results_count, 0) = 0
              AND query_text IS NOT NULL
            GROUP BY query_text
            ORDER BY search_count DESC, last_seen DESC
            LIMIT 15
            """,
            [cutoff],
        ).fetchall()

        daily_rows = conn.execute(
            """
            SELECT
                CAST(DATE_TRUNC('day', timestamp) AS DATE) AS day,
                COUNT(*) AS total_events,
                SUM(CASE WHEN event_type IN ('dashboard_open', 'workspace_open') THEN 1 ELSE 0 END) AS pbi_opens,
                SUM(CASE WHEN event_type = 'dictionary_handoff' THEN 1 ELSE 0 END) AS dd_handoffs
            FROM user_data.portal_events
            WHERE timestamp >= ?
            GROUP BY day
            ORDER BY day ASC
            """,
            [(datetime.now(timezone.utc) - timedelta(days=14)).replace(tzinfo=None)],
        ).fetchall()

        pending_sync_count = conn.execute(
            "SELECT COUNT(*) FROM user_data.pending_sync WHERE status = 'pending' OR status = 'queued'"
        ).fetchone()[0]

    total_searches = int(counts[3] or 0)
    zero_searches = int(counts[4] or 0)
    zero_rate = round((zero_searches / total_searches) * 100, 1) if total_searches else 0.0

    return {
        "window_days": days,
        "summary": {
            "dau": int(dau or 0),
            "wau": int(wau or 0),
            "mau": int(mau or 0),
            "total_events": int(counts[0] or 0),
            "pbi_opens": int(counts[1] or 0),
            "dictionary_handoffs": int(counts[2] or 0),
            "total_searches": total_searches,
            "zero_result_searches": zero_searches,
            "zero_result_rate_pct": zero_rate,
            "pending_access_requests": int(pending_reqs or 0),
            "pending_databricks_sync": int(pending_sync_count or 0),
        },
        "by_department": [
            {
                "department": r[0],
                "events": int(r[1]),
                "active_users": int(r[2]),
                "pbi_opens": int(r[3]),
                "dd_handoffs": int(r[4]),
            }
            for r in dept_rows
        ],
        "top_assets": [
            {
                "asset_id": r[0],
                "asset_name": r[1],
                "asset_type": r[2],
                "domain": r[3],
                "opens": int(r[4]),
                "unique_users": int(r[5]),
            }
            for r in top_assets_rows
        ],
        "zero_result_queries": [
            {
                "query": r[0],
                "search_count": int(r[1]),
                "last_seen": str(r[2]),
                "department": r[3],
            }
            for r in zero_rows
        ],
        "daily_trend": [
            {
                "day": str(r[0]),
                "total_events": int(r[1]),
                "pbi_opens": int(r[2]),
                "dd_handoffs": int(r[3]),
            }
            for r in daily_rows
        ],
    }


def enqueue_databricks_utilization_sync(actor_email: str) -> dict[str, Any]:
    """Queue current 30-day utilization snapshot into ``user_data.pending_sync`` for Databricks write-back.

    Uses an outbox pattern so the portal remains responsive and resilient when Databricks SQL
    warehouses are temporarily offline.
    """
    insights = get_utilization_insights(days=30)
    sync_id = f"util-{uuid.uuid4().hex[:8]}"
    now_iso = _utc_iso()
    conn = get_connection()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.pending_sync (sync_id, entity_type, entity_id, payload_json, status, created_at, created_by)
            VALUES (?, 'portal_utilization_snapshot', ?, ?, 'pending', ?, ?)
            """,
            [sync_id, now_iso[:10], json.dumps(insights), now_iso, actor_email],
        )
        pending_total = conn.execute(
            "SELECT COUNT(*) FROM user_data.pending_sync WHERE status IN ('pending', 'queued')"
        ).fetchone()[0]
    return {
        "sync_id": sync_id,
        "status": "pending",
        "queued_at": now_iso,
        "pending_queue_depth": int(pending_total),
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
    """Serialize ``user_data.portal_events`` over the past ``days`` into an RFC 4180 CSV string."""
    conn = get_connection()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(tzinfo=None)
    with _DB_LOCK:
        rows = conn.execute(
            """
            SELECT event_id, user_oid, user_email, department, event_type, asset_type, asset_id, query_text, results_count, timestamp
            FROM user_data.portal_events
            WHERE timestamp >= ?
            ORDER BY timestamp DESC
            """,
            [cutoff],
        ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["event_id", "user_oid", "user_email", "department", "event_type", "asset_type", "asset_id", "query_text", "results_count", "timestamp"]
    )
    for r in rows:
        writer.writerow([_sanitize_csv_cell(col) for col in r])
    return buf.getvalue()

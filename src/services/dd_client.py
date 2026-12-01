"""Companion Data Dictionary client (``dd-api`` HTTP with shared DuckDB and demo fallbacks)."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import duckdb
import httpx

from src.config import dictionary_api_required, get_dd_api_url, get_duckdb_catalog_path
from src.db import _DB_LOCK, _group_placeholders, get_connection
from src.services.demo_handoff import dictionary_table_link

logger = logging.getLogger(__name__)
_IDENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def is_valid_table_segment(segment: str) -> bool:
    """Return True if ``segment`` matches allowed Unity Catalog identifier characters without ``..``."""
    return bool(segment and _IDENT_RE.fullmatch(segment) and ".." not in segment)


def _query_local_uc_tables(
    effective_groups: list[str],
    pinned_ids: Optional[set[str]] = None,
    search_query: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Query authorized Unity Catalog tables from shared ``dict.duckdb`` or local demo tables.

    Fallback order:
    1. Read-only connection to ``DUCKDB_CATALOG_PATH`` (``tables_metadata`` + ``permissions_cache``)
       when that file exists and contains ``tables_metadata``.
    2. Portal's local ``user_data.demo_uc_tables`` / ``demo_uc_permissions`` (with column search).
    """
    pinned = pinned_ids or set()
    ph, params = _group_placeholders(effective_groups)
    catalog_path = get_duckdb_catalog_path()

    # Check if external shared dict.duckdb from datadictionnary exists and has tables_metadata.
    if Path(catalog_path).exists():
        try:
            # Open read_only=True so the portal never contends for write locks on the companion DB.
            ro_conn = duckdb.connect(catalog_path, read_only=True)
            try:
                has_tbl = ro_conn.execute(
                    "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'tables_metadata'"
                ).fetchone()[0]
                if has_tbl:
                    q_filter = ""
                    q_params = list(params)
                    if search_query:
                        like = f"%{search_query.lower()}%"
                        q_filter = (
                            "AND (LOWER(m.full_name) LIKE ? OR LOWER(COALESCE(m.comment, '')) LIKE ? "
                            "OR LOWER(m.schema_name) LIKE ?)"
                        )
                        q_params.extend([like, like, like])
                    rows = ro_conn.execute(
                        f"""
                        SELECT DISTINCT
                            m.full_name, m.catalog_name, m.schema_name, m.table_name,
                            m.comment, m.table_type, m.updated_at
                        FROM tables_metadata m
                        JOIN permissions_cache p ON m.full_name = p.table_full_name
                        WHERE (p.principal IN ({ph}) OR p.principal = 'SELECT_ALL_USERS')
                          {q_filter}
                        ORDER BY m.full_name
                        LIMIT 200
                        """,
                        q_params,
                    ).fetchall()
                    return [
                        {
                            "full_name": r[0],
                            "catalog_name": r[1],
                            "schema_name": r[2],
                            "table_name": r[3],
                            "table_description": r[4] or "",
                            "table_type": r[5] or "TABLE",
                            "dq_score": "—",
                            "dq_status": "PASS",
                            "steward_email": "data.steward@research-org.ca",
                            "domain": str(r[2]).title(),
                            "updated_at": str(r[6]) if r[6] else None,
                            "is_pinned": r[0] in pinned,
                        }
                        for r in rows
                    ]
            finally:
                ro_conn.close()
        except Exception as exc:
            logger.warning("Shared dict.duckdb lookup failed (%s); falling back to demo UC tables.", exc)

    conn = get_connection()
    q_filter = ""
    q_params = list(params)
    if search_query:
        like = f"%{search_query.lower()}%"
        q_filter = (
            "AND (LOWER(t.full_name) LIKE ? OR LOWER(t.table_description) LIKE ? "
            "OR LOWER(t.domain) LIKE ? OR EXISTS ("
            "  SELECT 1 FROM user_data.demo_uc_columns c "
            "  WHERE c.table_full_name = t.full_name "
            "    AND (LOWER(c.column_name) LIKE ? OR LOWER(c.description) LIKE ?)"
            "))"
        )
        q_params.extend([like, like, like, like, like])

    with _DB_LOCK:
        rows = conn.execute(
            f"""
            SELECT DISTINCT
                t.full_name, t.catalog_name, t.schema_name, t.table_name,
                t.table_description, t.table_type, t.dq_score, t.dq_status,
                t.steward_email, t.domain, t.updated_at
            FROM user_data.demo_uc_tables t
            JOIN user_data.demo_uc_permissions p ON t.full_name = p.table_full_name
            WHERE (p.principal IN ({ph}) OR p.principal = 'SELECT_ALL_USERS')
              {q_filter}
            ORDER BY t.full_name
            """,
            q_params,
        ).fetchall()

    return [
        {
            "full_name": r[0],
            "catalog_name": r[1],
            "schema_name": r[2],
            "table_name": r[3],
            "table_description": r[4],
            "table_type": r[5],
            "dq_score": r[6],
            "dq_status": r[7],
            "steward_email": r[8],
            "domain": r[9],
            "updated_at": r[10],
            "is_pinned": r[0] in pinned,
        }
        for r in rows
    ]


async def list_authorized_tables(
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]] | None:
    """List authorized Unity Catalog tables from ``dd-api`` when online, else local DuckDB.

    Returns None when the configured API is required and no authorized response is available.
    The admin simulator bypasses the API to avoid using the admin's original token.
    """
    dd_api = get_dd_api_url()
    pinned = pinned_ids or set()
    # Note: when admin is simulating another group set, use local push-down query so
    # effective_groups accurately reflects simulated groups rather than raw token claims.
    if dd_api and bearer_token and not is_simulating:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{dd_api}/api/v1/tables",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    for row in data:
                        row["domain"] = row.get("domain") or str(row.get("schema_name") or "").title()
                        row["steward_email"] = row.get("steward_email")
                        row["is_pinned"] = row.get("full_name", "") in pinned
                    return data
        except Exception as exc:
            logger.debug("dd-api unreachable (%s), using local Unity Catalog cache.", exc)

    if dictionary_api_required():
        return None
    return _query_local_uc_tables(effective_groups, pinned_ids=pinned)


async def search_tables(
    query: str,
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]]:
    """Search authorized Unity Catalog tables via ``dd-api`` or local DuckDB fallback."""
    dd_api = get_dd_api_url()
    pinned = pinned_ids or set()
    if dd_api and bearer_token and not is_simulating:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{dd_api}/api/v1/search",
                    params={"q": query},
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                if resp.status_code == 200:
                    results = resp.json()
                    seen: dict[str, dict[str, Any]] = {}
                    for r in results:
                        fn = r.get("full_name", "")
                        if fn and fn not in seen:
                            parts = fn.split(".")
                            seen[fn] = {
                                "full_name": fn,
                                "catalog_name": r.get("catalog_name") or (parts[0] if len(parts) == 3 else "research_org"),
                                "schema_name": r.get("schema_name") or (parts[1] if len(parts) == 3 else "default"),
                                "table_name": r.get("table_name") or (parts[2] if len(parts) == 3 else fn),
                                "table_description": r.get("description") or "",
                                "table_type": r.get("match_type", "Table"),
                                "dq_score": r.get("dq_score") or "",
                                "dq_status": r.get("dq_status"),
                                "steward_email": r.get("steward_email"),
                                "domain": r.get("domain") or (parts[1].title() if len(parts) == 3 else ""),
                                "is_pinned": fn in pinned,
                            }
                    return list(seen.values())
        except Exception as exc:
            logger.debug("dd-api search unreachable (%s), using local Unity Catalog cache.", exc)

    if dictionary_api_required():
        return []
    return _query_local_uc_tables(effective_groups, pinned_ids=pinned, search_query=query)


async def get_table_detail(
    full_name: str,
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
) -> Optional[dict[str, Any]]:
    """Fetch column-level detail and Data Dictionary deep link for a 3-part table name.

    Returns ``None`` if ``full_name`` is malformed, does not exist, or is not authorized
    for ``effective_groups``.
    """
    dd_api = get_dd_api_url()
    parts = full_name.split(".")
    if len(parts) != 3 or not all(is_valid_table_segment(p) for p in parts):
        return None
    dd_link = dictionary_table_link(full_name, is_simulating=is_simulating)

    if dd_api and bearer_token and not is_simulating:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                c_seg, s_seg, t_seg = (quote(p, safe="") for p in parts)
                resp = await client.get(
                    f"{dd_api}/api/v1/tables/{c_seg}/{s_seg}/{t_seg}",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    return {
                        "full_name": payload["full_name"],
                        "description": payload.get("description"),
                        "steward_email": payload.get("steward_email"),
                        "domain": payload.get("domain") or parts[1].title(),
                        "dq_score": payload.get("dq_score"),
                        "dq_status": payload.get("dq_status"),
                        "columns": payload.get("columns", []),
                        "dd_app_link": dd_link,
                    }
                if resp.status_code == 404:
                    return None
        except Exception as exc:
            logger.debug("dd-api detail unreachable (%s), using local DuckDB.", exc)

    if dictionary_api_required():
        return None
    ph, params = _group_placeholders(effective_groups)
    conn = get_connection()
    with _DB_LOCK:
        row = conn.execute(
            f"""
            SELECT t.full_name, t.table_description, t.steward_email, t.domain, t.dq_score, t.dq_status
            FROM user_data.demo_uc_tables t
            JOIN user_data.demo_uc_permissions p ON t.full_name = p.table_full_name
            WHERE t.full_name = ?
              AND (p.principal IN ({ph}) OR p.principal = 'SELECT_ALL_USERS')
            LIMIT 1
            """,
            [full_name] + params,
        ).fetchone()
        if not row:
            return None
        cols = conn.execute(
            """
            SELECT column_name, data_type, description
            FROM user_data.demo_uc_columns
            WHERE table_full_name = ?
            ORDER BY column_name
            """,
            [full_name],
        ).fetchall()

    return {
        "full_name": row[0],
        "description": row[1],
        "steward_email": row[2],
        "domain": row[3],
        "dq_score": row[4],
        "dq_status": row[5],
        "columns": [
            {"column_name": c[0], "data_type": c[1], "description": c[2]}
            for c in cols
        ],
        "dd_app_link": dd_link,
    }

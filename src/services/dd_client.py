"""Companion Data Dictionary client (``dd-api`` HTTP with RO DuckDB and demo fallbacks)."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import duckdb
import httpx

from src.config import dictionary_api_required, get_dd_api_url, get_duckdb_catalog_path
from src.db import _group_placeholders, read_ro_table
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
    """Query authorized Unity Catalog tables from shared ``dict.duckdb`` (RO) or local RO snapshot."""
    pinned = pinned_ids or set()
    ph, params = _group_placeholders(effective_groups)
    catalog_path = get_duckdb_catalog_path()

    if Path(catalog_path).exists():
        try:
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
                        # The permission filter uses placeholders; query text and groups are bound.
                        f"SELECT DISTINCT m.full_name, m.catalog_name, m.schema_name, m.table_name, "  # nosec B608
                        f"m.comment, m.table_type, m.updated_at FROM tables_metadata m "
                        f"JOIN permissions_cache p ON m.full_name = p.table_full_name "
                        f"WHERE (p.principal IN ({ph}) OR p.principal = 'SELECT_ALL_USERS') "
                        f"{q_filter} ORDER BY m.full_name LIMIT 200",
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

    caller = {g for g in effective_groups if g} | {"SELECT_ALL_USERS"}
    allowed_names = {
        str(p.get("table_full_name") or "")
        for p in read_ro_table("demo_uc_permissions")
        if str(p.get("principal") or "") in caller
    }
    if not allowed_names:
        return []

    cols_by_table: dict[str, list[dict[str, Any]]] = {}
    if search_query:
        for c in read_ro_table("demo_uc_columns"):
            cols_by_table.setdefault(str(c.get("table_full_name") or ""), []).append(c)

    needle = search_query.lower() if search_query else ""
    results: list[dict[str, Any]] = []
    for t in read_ro_table("demo_uc_tables"):
        fn = str(t.get("full_name") or "")
        if fn not in allowed_names:
            continue
        if needle:
            in_table = (
                needle in fn.lower()
                or needle in str(t.get("table_description") or "").lower()
                or needle in str(t.get("domain") or "").lower()
            )
            in_cols = any(
                needle in str(c.get("column_name") or "").lower()
                or needle in str(c.get("description") or "").lower()
                for c in cols_by_table.get(fn, [])
            )
            if not (in_table or in_cols):
                continue
        results.append(
            {
                "full_name": fn,
                "catalog_name": str(t.get("catalog_name") or ""),
                "schema_name": str(t.get("schema_name") or ""),
                "table_name": str(t.get("table_name") or ""),
                "table_description": str(t.get("table_description") or ""),
                "table_type": str(t.get("table_type") or "TABLE"),
                "dq_score": str(t.get("dq_score") or ""),
                "dq_status": str(t.get("dq_status") or ""),
                "steward_email": str(t.get("steward_email") or ""),
                "domain": str(t.get("domain") or ""),
                "updated_at": t.get("updated_at"),
                "is_pinned": fn in pinned,
            }
        )
    results.sort(key=lambda r: r["full_name"])
    return results


async def list_authorized_tables(
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
    pinned_ids: Optional[set[str]] = None,
) -> list[dict[str, Any]] | None:
    """List authorized Unity Catalog tables from ``dd-api`` when online, else local RO DuckDB."""
    dd_api = get_dd_api_url()
    pinned = pinned_ids or set()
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
    *,
    report_unavailable: bool = False,
) -> list[dict[str, Any]] | None:
    """Search authorized tables and optionally distinguish an unavailable index from a miss."""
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
        return None if report_unavailable else []
    return _query_local_uc_tables(effective_groups, pinned_ids=pinned, search_query=query)


async def get_table_detail(
    full_name: str,
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
) -> Optional[dict[str, Any]]:
    """Fetch column-level detail and Data Dictionary deep link for a 3-part table name."""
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
            logger.debug("dd-api detail unreachable (%s), using local RO DuckDB.", exc)

    if dictionary_api_required():
        return None

    caller = {g for g in effective_groups if g} | {"SELECT_ALL_USERS"}
    has_perm = any(
        p.get("table_full_name") == full_name and str(p.get("principal") or "") in caller
        for p in read_ro_table("demo_uc_permissions")
    )
    if not has_perm:
        return None

    table_row = next((t for t in read_ro_table("demo_uc_tables") if t.get("full_name") == full_name), None)
    if not table_row:
        return None

    cols = [
        {
            "column_name": str(c["column_name"]),
            "data_type": str(c["data_type"]),
            "description": c.get("description"),
        }
        for c in read_ro_table("demo_uc_columns")
        if c.get("table_full_name") == full_name
    ]
    cols.sort(key=lambda c: c["column_name"])

    return {
        "full_name": str(table_row["full_name"]),
        "description": table_row.get("table_description"),
        "steward_email": table_row.get("steward_email"),
        "domain": table_row.get("domain"),
        "dq_score": table_row.get("dq_score"),
        "dq_status": table_row.get("dq_status"),
        "columns": cols,
        "dd_app_link": dd_link,
    }

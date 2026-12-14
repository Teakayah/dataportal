"""Companion Data Dictionary client (``dd-api`` HTTP with RO DuckDB and demo fallbacks)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hashlib
import logging
import re
import threading
import time
import weakref
from dataclasses import dataclass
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
_DD_CACHE_LOCK = threading.Lock()
_DD_API_CACHE: dict[tuple[Any, ...], tuple[float, Any]] = {}
_DD_CACHE_TTL_S = 120.0
_MAX_DD_CACHE_ENTRIES = 128
_ORIG_ASYNC_CLIENT = httpx.AsyncClient
_POOLED_ASYNC_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    weakref.WeakKeyDictionary()
)


@asynccontextmanager
async def _borrow_async_client():
    """Reuse a per-event-loop keep-alive ``AsyncClient`` unless tests monkeypatch ``httpx.AsyncClient``."""
    if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
        async with httpx.AsyncClient(timeout=10.0) as client:
            yield client
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        async with httpx.AsyncClient(timeout=10.0) as client:
            yield client
        return
    client = _POOLED_ASYNC_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = _ORIG_ASYNC_CLIENT(timeout=10.0)
        _POOLED_ASYNC_CLIENTS[loop] = client
    yield client


def clear_dd_cache() -> None:
    """Clear the bounded ``dd-api`` HTTP read cache."""
    with _DD_CACHE_LOCK:
        _DD_API_CACHE.clear()


def _dd_cache_get(key: tuple[Any, ...]) -> Any:
    now = time.monotonic()
    with _DD_CACHE_LOCK:
        entry = _DD_API_CACHE.get(key)
        if entry is None:
            return None
        expires_at, payload = entry
        if now < expires_at:
            return payload
        _DD_API_CACHE.pop(key, None)
    return None


def _dd_cache_set(key: tuple[Any, ...], payload: Any, ttl_seconds: float = _DD_CACHE_TTL_S) -> None:
    if ttl_seconds <= 0:
        return
    now = time.monotonic()
    with _DD_CACHE_LOCK:
        expired = [k for k, (exp, _) in _DD_API_CACHE.items() if now >= exp]
        for k in expired:
            _DD_API_CACHE.pop(k, None)
        _DD_API_CACHE.pop(key, None)
        while len(_DD_API_CACHE) >= _MAX_DD_CACHE_ENTRIES:
            oldest = next(iter(_DD_API_CACHE))
            _DD_API_CACHE.pop(oldest, None)
        _DD_API_CACHE[key] = (now + ttl_seconds, payload)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_valid_table_segment(segment: str) -> bool:
    """Return True if ``segment`` matches allowed Unity Catalog identifier characters without ``..``."""
    return bool(segment and _IDENT_RE.fullmatch(segment) and ".." not in segment)


def _query_duckdb_uc_tables(
    catalog_path: str,
    ph: str,
    params: list[Any],
    pinned: set[str],
    search_query: Optional[str],
) -> Optional[list[dict[str, Any]]]:
    """Query shared read-only ``dict.duckdb`` if present; return None to fall back."""
    if not Path(catalog_path).exists():
        return None
    try:
        ro_conn = duckdb.connect(catalog_path, read_only=True)
        try:
            has_tbl = ro_conn.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'tables_metadata'"
            ).fetchone()[0]
            if not has_tbl:
                return None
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
        return None


def _demo_table_matches_needle(
    table: dict[str, Any],
    full_name: str,
    needle: str,
    cols_by_table: dict[str, list[dict[str, Any]]],
) -> bool:
    """Return True if a demo UC table or any of its columns match ``needle``."""
    if not needle:
        return True
    if (
        needle in full_name.lower()
        or needle in str(table.get("table_description") or "").lower()
        or needle in str(table.get("domain") or "").lower()
    ):
        return True
    return any(
        needle in str(c.get("column_name") or "").lower()
        or needle in str(c.get("description") or "").lower()
        for c in cols_by_table.get(full_name, [])
    )


def _query_demo_uc_tables(
    effective_groups: list[str],
    pinned: set[str],
    search_query: Optional[str],
) -> list[dict[str, Any]]:
    """Query demo UC fixture tables when shared ``dict.duckdb`` is absent."""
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
        if fn not in allowed_names or not _demo_table_matches_needle(t, fn, needle, cols_by_table):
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


def _query_local_uc_tables(
    effective_groups: list[str],
    pinned_ids: Optional[set[str]] = None,
    search_query: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Query authorized Unity Catalog tables from shared ``dict.duckdb`` (RO) or local RO snapshot."""
    pinned = pinned_ids or set()
    ph, params = _group_placeholders(effective_groups)
    duckdb_rows = _query_duckdb_uc_tables(
        get_duckdb_catalog_path(), ph, list(params), pinned, search_query
    )
    if duckdb_rows is not None:
        return duckdb_rows
    return _query_demo_uc_tables(effective_groups, pinned, search_query)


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
        ck = ("list", dd_api, _token_hash(bearer_token))
        if (cached := _dd_cache_get(ck)) is not None:
            return [{**row, "is_pinned": row.get("full_name", "") in pinned} for row in cached]
        try:
            async with _borrow_async_client() as client:
                resp = await client.get(
                    f"{dd_api}/api/v1/tables",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    normalized: list[dict[str, Any]] = []
                    for row in data:
                        normalized.append({
                            **row,
                            "domain": row.get("domain") or str(row.get("schema_name") or "").title(),
                            "steward_email": row.get("steward_email"),
                        })
                    _dd_cache_set(ck, normalized)
                    return [{**row, "is_pinned": row.get("full_name", "") in pinned} for row in normalized]
                if resp.status_code in (401, 403):
                    return None
        except Exception as exc:
            logger.debug("dd-api unreachable (%s), using local Unity Catalog cache.", exc)

    if dictionary_api_required():
        return None
    return _query_local_uc_tables(effective_groups, pinned_ids=pinned)


@dataclass(frozen=True)
class DatasetPage:
    results: list[dict[str, Any]]
    total_count: int


async def search_table_page(
    query: str,
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
    pinned_ids: Optional[set[str]] = None,
    *,
    offset: int = 0,
    limit: int = 25,
) -> DatasetPage | None:
    """Page through Dictionary results, or the local catalog in standalone mode."""
    dd_api = get_dd_api_url()
    pinned = pinned_ids or set()
    if dd_api and bearer_token and not is_simulating:
        ck = ("search", dd_api, _token_hash(bearer_token), query, int(offset), int(limit))
        if (cached := _dd_cache_get(ck)) is not None:
            cached_rows, cached_total = cached
            return DatasetPage(
                [{**row, "is_pinned": row["full_name"] in pinned} for row in cached_rows],
                cached_total,
            )
        try:
            async with _borrow_async_client() as client:
                resp = await client.get(
                    f"{dd_api}/api/v1/search/datasets",
                    params={"q": query, "offset": offset, "limit": limit},
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                if resp.status_code in (401, 403):
                    return None
                resp.raise_for_status()
                page = resp.json()
                rows = []
                for result in page["results"]:
                    full_name = result["full_name"]
                    catalog, schema, table = full_name.split(".", maxsplit=2)
                    rows.append({
                        **result,
                        "catalog_name": result.get("catalog_name") or catalog,
                        "schema_name": result.get("schema_name") or schema,
                        "table_name": result.get("table_name") or table,
                        "table_description": result.get("table_description") or "",
                        "domain": result.get("domain") or schema.title(),
                    })
                total_count = int(page["total_count"])
                _dd_cache_set(ck, (rows, total_count))
                return DatasetPage(
                    [{**row, "is_pinned": row["full_name"] in pinned} for row in rows],
                    total_count,
                )
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            logger.debug("Dictionary dataset search unavailable (%s).", type(exc).__name__)

    if dictionary_api_required():
        return None
    results = _query_local_uc_tables(effective_groups, pinned_ids=pinned, search_query=query)
    return DatasetPage(results[offset:offset + limit], len(results))


async def search_tables(
    query: str,
    effective_groups: list[str],
    bearer_token: Optional[str] = None,
    is_simulating: bool = False,
    pinned_ids: Optional[set[str]] = None,
    *,
    report_unavailable: bool = False,
) -> list[dict[str, Any]] | None:
    """Return the first page through the existing list-returning search interface."""
    page = await search_table_page(query, effective_groups, bearer_token, is_simulating, pinned_ids, limit=50)
    if page is None:
        return None if report_unavailable else []
    return page.results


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
        ck = ("detail", dd_api, _token_hash(bearer_token), full_name)
        if (cached := _dd_cache_get(ck)) is not None:
            return {**cached, "dd_app_link": dd_link}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                c_seg, s_seg, t_seg = (quote(p, safe="") for p in parts)
                resp = await client.get(
                    f"{dd_api}/api/v1/tables/{c_seg}/{s_seg}/{t_seg}",
                    headers={"Authorization": f"Bearer {bearer_token}"},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    detail_data = {
                        "full_name": payload["full_name"],
                        "description": payload.get("description"),
                        "steward_email": payload.get("steward_email"),
                        "domain": payload.get("domain") or parts[1].title(),
                        "dq_score": payload.get("dq_score"),
                        "dq_status": payload.get("dq_status"),
                        "columns": payload.get("columns", []),
                        "dd_app_link": dd_link,
                    }
                    _dd_cache_set(ck, detail_data)
                    return dict(detail_data)
                if resp.status_code in (401, 403, 404):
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

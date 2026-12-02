"""Deterministic performance, concurrency, scalability, and Streamlit render-budget tests.

Covers:
1. Warm FastAPI latency budgets across health, portal, search, assistant, and admin analytics endpoints.
2. Concurrent mixed read/write load against RO DuckDB snapshots + Redis WriteBehindStore overlay.
3. RBAC query scalability on a synthetic 200-workspace / 500-dashboard / 50-group RO DuckDB snapshot.
4. `platform_ui` CSS & i18n asset size budgets and Streamlit `AppTest` render timings.
"""
from __future__ import annotations

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from platform_core.db import build_snapshot_db
from platform_ui.theme import DEFAULT_BRAND_PROFILE, build_theme_css
from streamlit.testing.v1 import AppTest

from src.db import (
    _build_seed_tables,
    _utc_iso,
    list_authorized_dashboards,
    list_authorized_workspaces,
    read_table_merged,
    reset_connections,
)
from src.main import app
from src.services import session_store

pytestmark = pytest.mark.performance

ROOT = Path(__file__).resolve().parent.parent


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Return the nearest-rank percentile (0–100) from a non-empty sorted list of floats."""
    assert sorted_values, "Cannot compute percentile of an empty sample list"
    idx = min(len(sorted_values) - 1, max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))))
    return sorted_values[idx]


def _measure_endpoint(
    client: TestClient,
    method: str,
    path: str,
    *,
    warmup: int = 2,
    iterations: int = 15,
    **request_kwargs,
) -> dict[str, float]:
    """Run ``warmup`` unmeasured calls then ``iterations`` timed calls and return ms stats."""
    for _ in range(warmup):
        resp = client.request(method, path, **request_kwargs)
        assert resp.status_code == 200, f"Warmup failed for {method} {path}: {resp.status_code} {resp.text}"

    samples_ms: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        resp = client.request(method, path, **request_kwargs)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert resp.status_code == 200, f"Request failed for {method} {path}: {resp.status_code} {resp.text}"
        samples_ms.append(elapsed_ms)

    samples_ms.sort()
    return {
        "p50_ms": statistics.median(samples_ms),
        "p95_ms": _percentile(samples_ms, 95.0),
        "max_ms": samples_ms[-1],
    }


@pytest.fixture()
def perf_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated FastAPI ``TestClient`` backed by a fresh temp RO DuckDB + Redis write-behind runtime."""
    db_file = tmp_path / "perf_portal.duckdb"
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("PORTAL_SNAPSHOT_PATH", str(db_file))
    monkeypatch.setenv("USER_DATA_PATH", str(db_file))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "missing_dict.duckdb"))
    monkeypatch.setenv("DD_API_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    reset_connections()
    session_store.clear_sessions()
    with TestClient(app) as tc:
        yield tc
    session_store.clear_sessions()
    reset_connections()


def test_api_latency_budgets(perf_client: TestClient):
    """Verify warm p50, p95, and max latency stay within defined budgets across core endpoints."""
    admin_headers = {"Authorization": "Bearer mock-admin"}
    finance_headers = {"Authorization": "Bearer mock-finance"}

    assert perf_client.get("/api/v1/portal/bootstrap", headers=admin_headers).status_code == 200

    budgets = [
        ("GET", "/health/live", {}, 25.0, 60.0),
        ("GET", "/health/ready", {}, 50.0, 120.0),
        ("GET", "/api/v1/portal/bootstrap", {"headers": finance_headers}, 150.0, 350.0),
        ("GET", "/api/v1/portal/workspaces", {"headers": finance_headers}, 100.0, 250.0),
        ("GET", "/api/v1/portal/dashboards", {"headers": finance_headers}, 100.0, 250.0),
        ("GET", "/api/v1/portal/search?q=grant", {"headers": finance_headers}, 150.0, 350.0),
        (
            "POST",
            "/api/v1/portal/assistant",
            {
                "headers": finance_headers,
                "json": {
                    "intent": "kpi_dashboard",
                    "domain": "Finance",
                    "question": "Where can I inspect operating margin and budget variance?",
                },
            },
            150.0,
            350.0,
        ),
        ("GET", "/api/v1/admin/analytics", {"headers": admin_headers}, 150.0, 350.0),
    ]

    for method, path, kwargs, p95_budget_ms, max_budget_ms in budgets:
        stats = _measure_endpoint(perf_client, method, path, **kwargs)
        assert stats["p95_ms"] <= p95_budget_ms, (
            f"{method} {path} exceeded p95 budget ({stats['p95_ms']:.2f}ms > {p95_budget_ms:.2f}ms; "
            f"p50={stats['p50_ms']:.2f}ms, max={stats['max_ms']:.2f}ms)"
        )
        assert stats["max_ms"] <= max_budget_ms, (
            f"{method} {path} exceeded max budget ({stats['max_ms']:.2f}ms > {max_budget_ms:.2f}ms)"
        )


def test_concurrent_load_and_write_behind_contention(perf_client: TestClient):
    """Simulate concurrent reads, telemetry event writes, and searches against RO DuckDB + Redis overlay."""
    finance_headers = {"Authorization": "Bearer mock-finance"}
    research_headers = {"Authorization": "Bearer mock-research"}

    initial_events = len(read_table_merged("portal_events"))
    total_tasks = 48

    def _run_mixed_request(idx: int) -> tuple[int, float]:
        kind = idx % 3
        t0 = time.perf_counter()
        if kind == 0:
            resp = perf_client.get("/api/v1/portal/bootstrap", headers=finance_headers)
        elif kind == 1:
            resp = perf_client.post(
                "/api/v1/portal/events",
                headers=research_headers,
                json={
                    "event_type": "dashboard_open",
                    "asset_type": "dashboard",
                    "asset_id": "db-research-portfolio",
                },
            )
        else:
            resp = perf_client.get("/api/v1/portal/search?q=budget", headers=finance_headers)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return resp.status_code, elapsed_ms

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_run_mixed_request, range(total_tasks)))

    statuses = [code for code, _ in outcomes]
    latencies_ms = sorted(ms for _, ms in outcomes)

    non_200 = [code for code in statuses if code != 200]
    assert not non_200, f"Concurrent requests returned non-200 status codes: {non_200}"

    p95_ms = _percentile(latencies_ms, 95.0)
    assert p95_ms <= 500.0, (
        f"Concurrent mixed load p95 latency exceeded 500ms budget: {p95_ms:.2f}ms "
        f"(p50={statistics.median(latencies_ms):.2f}ms, max={latencies_ms[-1]:.2f}ms)"
    )

    final_events = len(read_table_merged("portal_events"))
    assert final_events - initial_events == 32, (
        f"Expected 32 persisted telemetry events from concurrent load, got {final_events - initial_events}"
    )


def test_ro_duckdb_snapshot_rbac_scalability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Benchmark RBAC resolution on 200 workspaces, 500 dashboards, and 50 Entra groups in RO DuckDB."""
    snap_file = tmp_path / "rbac_scale.duckdb"
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("PORTAL_SNAPSHOT_PATH", str(snap_file))
    monkeypatch.setenv("USER_DATA_PATH", str(snap_file))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "missing_dict.duckdb"))
    monkeypatch.setenv("REDIS_URL", "")
    reset_connections()

    try:
        groups = [f"entra_grp_{i:02d}" for i in range(50)]
        now_iso = "2026-11-15T00:00:00Z"

        tables = _build_seed_tables(include_demo=False)
        tables["portal_workspaces"] = [
            {
                "workspace_id": f"ws-scale-{i:03d}",
                "name": f"Scale Workspace {i:03d}",
                "description": f"Synthetic workspace {i} for RBAC benchmark.",
                "domain": f"Domain-{i % 6}",
                "steward_email": "steward@research-org.ca",
                "pbi_workspace_guid": f"00000000-0000-4000-8000-{i:012d}",
                "workspace_url": f"https://app.powerbi.com/groups/scale-{i:03d}",
                "is_discoverable": i % 2 == 0,
                "sync_source": "curated",
                "last_synced_at": now_iso,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            for i in range(200)
        ]
        tables["portal_dashboards"] = [
            {
                "dashboard_id": f"db-scale-{i:03d}",
                "workspace_id": f"ws-scale-{i % 200:03d}",
                "name": f"Scale Dashboard {i:03d}",
                "description": f"Synthetic dashboard {i} for RBAC benchmark.",
                "report_type": "Report",
                "pbi_report_guid": f"11111111-0000-4000-8000-{i:012d}",
                "embed_or_deep_url": f"https://app.powerbi.com/reports/scale-{i:03d}",
                "domain": f"Domain-{i % 6}",
                "steward_email": "steward@research-org.ca",
                "refresh_cadence": "Daily · 05:00 UTC",
                "last_refreshed_at": now_iso,
                "is_featured": i % 10 == 0,
                "is_discoverable": i % 2 == 0,
                "linked_tables": json.dumps([f"research_org.domain{i % 6}.tbl_{i % 20}"]),
                "tags": json.dumps(["Scale", f"Tag-{i % 8}"]),
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            for i in range(500)
        ]
        perm_rows: list[dict[str, str]] = []
        for i in range(200):
            perm_rows.append({"perm_id": f"workspace:ws-scale-{i:03d}:{groups[i % 50]}", "asset_type": "workspace", "asset_id": f"ws-scale-{i:03d}", "principal": groups[i % 50], "privilege": "VIEW"})
            perm_rows.append({"perm_id": f"workspace:ws-scale-{i:03d}:{groups[(i + 7) % 50]}", "asset_type": "workspace", "asset_id": f"ws-scale-{i:03d}", "principal": groups[(i + 7) % 50], "privilege": "VIEW"})
        for i in range(500):
            perm_rows.append({"perm_id": f"dashboard:db-scale-{i:03d}:{groups[i % 50]}", "asset_type": "dashboard", "asset_id": f"db-scale-{i:03d}", "principal": groups[i % 50], "privilege": "VIEW"})
            perm_rows.append({"perm_id": f"dashboard:db-scale-{i:03d}:{groups[(i + 13) % 50]}", "asset_type": "dashboard", "asset_id": f"db-scale-{i:03d}", "principal": groups[(i + 13) % 50], "privilege": "VIEW"})
        tables["portal_permissions"] = perm_rows

        build_snapshot_db(snap_file, tables, _utc_iso(), generation=1)

        caller_groups = groups[:10]
        caller_group_set = set(caller_groups)

        expected_granted_ws = sum(
            1 for i in range(200) if groups[i % 50] in caller_group_set or groups[(i + 7) % 50] in caller_group_set
        )
        expected_granted_db = sum(
            1 for i in range(500) if groups[i % 50] in caller_group_set or groups[(i + 13) % 50] in caller_group_set
        )

        # Warmup
        list_authorized_workspaces(caller_groups, include_discoverable=True)
        list_authorized_dashboards(caller_groups, include_discoverable=True)

        ws_latencies: list[float] = []
        db_latencies: list[float] = []
        last_ws = []
        last_db = []
        for _ in range(15):
            t0 = time.perf_counter()
            last_ws = list_authorized_workspaces(caller_groups, include_discoverable=True)
            ws_latencies.append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            last_db = list_authorized_dashboards(caller_groups, include_discoverable=True)
            db_latencies.append((time.perf_counter() - t0) * 1000.0)

        ws_latencies.sort()
        db_latencies.sort()

        assert _percentile(ws_latencies, 95.0) <= 150.0, (
            f"list_authorized_workspaces p95 exceeded 150ms: {_percentile(ws_latencies, 95.0):.2f}ms"
        )
        assert _percentile(db_latencies, 95.0) <= 200.0, (
            f"list_authorized_dashboards p95 exceeded 200ms: {_percentile(db_latencies, 95.0):.2f}ms"
        )

        synth_ws_granted = [w for w in last_ws if w["workspace_id"].startswith("ws-scale-") and w["has_access"]]
        synth_ws_locked = [w for w in last_ws if w["workspace_id"].startswith("ws-scale-") and not w["has_access"]]
        assert len(synth_ws_granted) == expected_granted_ws
        assert all(w["is_discoverable"] for w in synth_ws_locked)

        synth_db_granted = [d for d in last_db if d["dashboard_id"].startswith("db-scale-") and d["has_access"]]
        synth_db_locked = [d for d in last_db if d["dashboard_id"].startswith("db-scale-") and not d["has_access"]]
        assert len(synth_db_granted) == expected_granted_db
        assert all(d["is_discoverable"] for d in synth_db_locked)

        t0 = time.perf_counter()
        granted_only_ws = list_authorized_workspaces(caller_groups, include_discoverable=False)
        granted_only_db = list_authorized_dashboards(caller_groups, include_discoverable=False)
        assert (time.perf_counter() - t0) * 1000.0 <= 250.0
        assert sum(1 for w in granted_only_ws if w["workspace_id"].startswith("ws-scale-")) == expected_granted_ws
        assert sum(1 for d in granted_only_db if d["dashboard_id"].startswith("db-scale-")) == expected_granted_db
        assert all(w["has_access"] for w in granted_only_ws)
        assert all(d["has_access"] for d in granted_only_db)

        empty_ws = list_authorized_workspaces([], include_discoverable=False)
        assert not any(w["workspace_id"].startswith("ws-scale-") for w in empty_ws)
    finally:
        reset_connections()


def test_streamlit_asset_budgets_and_render_latency(perf_client: TestClient):
    """Verify `platform_ui` CSS & locale budgets plus Streamlit AppTest render latency."""
    css = build_theme_css(DEFAULT_BRAND_PROFILE, theme_mode="system", airgapped=True)
    assert 500 < len(css.encode("utf-8")) <= 30_000

    for fname in ("en.json", "fr.json"):
        raw = (ROOT / "locale" / fname).read_bytes()
        assert 2_000 < len(raw) <= 60_000

    t0 = time.perf_counter()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15)
    at.run()
    cold_ms = (time.perf_counter() - t0) * 1000.0
    assert not at.exception
    assert cold_ms <= 5_000.0, f"Cold Streamlit sign-in render took {cold_ms:.1f}ms"

    t1 = time.perf_counter()
    next(b for b in at.button if b.key == "platform_persona_finance").click().run()
    warm_ms = (time.perf_counter() - t1) * 1000.0
    assert not at.exception
    assert warm_ms <= 3_000.0, f"Authenticated Overview render took {warm_ms:.1f}ms"

"""Deterministic performance, concurrency, scalability, and asset-budget tests.

Covers:
1. Warm API latency budgets across health, portal, search, assistant, and admin analytics endpoints.
2. Concurrent read/write load & DuckDB ``_DB_LOCK`` contention via ``ThreadPoolExecutor``.
3. SQL push-down RBAC query scalability on a synthetic 200-workspace / 500-dashboard / 50-group catalog.
4. Frontend built bundle byte-size budgets and in-process ASGI Playwright page-load timings.
"""
from __future__ import annotations

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from src.db import (
    _DB_LOCK,
    get_connection,
    list_authorized_dashboards,
    list_authorized_workspaces,
    reset_connections,
)
from src.main import app

pytestmark = pytest.mark.performance

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIST = ROOT / "frontend" / "dist"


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
    """Provide an isolated FastAPI ``TestClient`` backed by a fresh temp DuckDB file."""
    db_file = tmp_path / "perf_portal.duckdb"
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("USER_DATA_PATH", str(db_file))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "missing_dict.duckdb"))
    monkeypatch.setenv("DD_API_URL", "")
    reset_connections()
    with TestClient(app) as tc:
        yield tc
    reset_connections()


# ---------------------------------------------------------------------------
# 1. API Latency Budgets
# ---------------------------------------------------------------------------


def test_api_latency_budgets(perf_client: TestClient):
    """Verify warm p50, p95, and max latency stay within defined budgets across core endpoints."""
    admin_headers = {"Authorization": "Bearer mock-admin"}
    finance_headers = {"Authorization": "Bearer mock-finance"}

    # Prime DuckDB connection & FastAPI dependencies before timing individual routes.
    assert perf_client.get("/api/v1/portal/bootstrap", headers=admin_headers).status_code == 200

    budgets = [
        ("GET", "/health/live", {}, 25.0, 60.0),
        ("GET", "/health/ready", {}, 35.0, 80.0),
        ("GET", "/api/v1/portal/bootstrap", {"headers": finance_headers}, 150.0, 300.0),
        ("GET", "/api/v1/portal/workspaces", {"headers": finance_headers}, 100.0, 200.0),
        ("GET", "/api/v1/portal/dashboards", {"headers": finance_headers}, 100.0, 200.0),
        ("GET", "/api/v1/portal/search?q=grant", {"headers": finance_headers}, 150.0, 300.0),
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
            300.0,
        ),
        ("GET", "/api/v1/admin/analytics", {"headers": admin_headers}, 150.0, 300.0),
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


# ---------------------------------------------------------------------------
# 2. Concurrent Load & DuckDB Lock Contention
# ---------------------------------------------------------------------------


def test_concurrent_load_and_duckdb_lock_contention(perf_client: TestClient):
    """Simulate concurrent reads, telemetry event writes, and searches under ``_DB_LOCK``."""
    finance_headers = {"Authorization": "Bearer mock-finance"}
    research_headers = {"Authorization": "Bearer mock-research"}

    # Capture baseline event count before concurrent load.
    conn = get_connection()
    with _DB_LOCK:
        initial_events = conn.execute("SELECT COUNT(*) FROM user_data.portal_events").fetchone()[0]

    total_tasks = 48  # 16 bootstraps + 16 event writes + 16 searches (which also write telemetry)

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

    # 16 explicit /events POSTs + 16 /search GETs = 32 new portal_events rows must be durably persisted.
    with _DB_LOCK:
        final_events = conn.execute("SELECT COUNT(*) FROM user_data.portal_events").fetchone()[0]
    assert final_events - initial_events == 32, (
        f"Expected 32 persisted telemetry events from concurrent load, got {final_events - initial_events}"
    )


# ---------------------------------------------------------------------------
# 3. SQL Push-Down RBAC Scalability
# ---------------------------------------------------------------------------


def test_sql_pushdown_rbac_scalability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Benchmark SQL push-down RBAC on 200 workspaces, 500 dashboards, and 50 Entra groups."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("USER_DATA_PATH", str(tmp_path / "rbac_scale.duckdb"))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "missing_dict.duckdb"))
    reset_connections()

    try:
        conn = get_connection()
        groups = [f"entra_grp_{i:02d}" for i in range(50)]
        now_iso = "2026-11-15T00:00:00Z"

        ws_rows = [
            (
                f"ws-scale-{i:03d}",
                f"Scale Workspace {i:03d}",
                f"Synthetic workspace {i} for RBAC push-down benchmark.",
                f"Domain-{i % 6}",
                "steward@research-org.ca",
                f"00000000-0000-4000-8000-{i:012d}",
                f"https://app.powerbi.com/groups/scale-{i:03d}",
                i % 2 == 0,  # 100 discoverable, 100 non-discoverable
                "curated",
                now_iso,
                now_iso,
                now_iso,
            )
            for i in range(200)
        ]

        db_rows = [
            (
                f"db-scale-{i:03d}",
                f"ws-scale-{i % 200:03d}",
                f"Scale Dashboard {i:03d}",
                f"Synthetic dashboard {i} for RBAC push-down benchmark.",
                "Report",
                f"11111111-0000-4000-8000-{i:012d}",
                f"https://app.powerbi.com/reports/scale-{i:03d}",
                f"Domain-{i % 6}",
                "steward@research-org.ca",
                "Daily · 05:00 UTC",
                now_iso,
                i % 10 == 0,
                i % 2 == 0,  # 250 discoverable, 250 non-discoverable
                json.dumps([f"research_org.domain{i % 6}.tbl_{i % 20}"]),
                json.dumps(["Scale", f"Tag-{i % 8}"]),
                now_iso,
                now_iso,
            )
            for i in range(500)
        ]

        perm_rows: list[tuple[str, str, str, str]] = []
        for i in range(200):
            perm_rows.append(("workspace", f"ws-scale-{i:03d}", groups[i % 50], "VIEW"))
            perm_rows.append(("workspace", f"ws-scale-{i:03d}", groups[(i + 7) % 50], "VIEW"))
        for i in range(500):
            perm_rows.append(("dashboard", f"db-scale-{i:03d}", groups[i % 50], "VIEW"))
            perm_rows.append(("dashboard", f"db-scale-{i:03d}", groups[(i + 13) % 50], "VIEW"))

        with _DB_LOCK:
            conn.executemany(
                "INSERT INTO user_data.portal_workspaces VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ws_rows,
            )
            conn.executemany(
                "INSERT INTO user_data.portal_dashboards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                db_rows,
            )
            conn.executemany("INSERT INTO user_data.portal_permissions VALUES (?, ?, ?, ?)", perm_rows)

        caller_groups = groups[:10]
        caller_group_set = set(caller_groups)

        # Compute exact expected synthetic workspace & dashboard grant counts for correctness verification.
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

        assert _percentile(ws_latencies, 95.0) <= 100.0, (
            f"list_authorized_workspaces p95 exceeded 100ms at 200-workspace scale: "
            f"{_percentile(ws_latencies, 95.0):.2f}ms"
        )
        assert _percentile(db_latencies, 95.0) <= 150.0, (
            f"list_authorized_dashboards p95 exceeded 150ms at 500-dashboard scale: "
            f"{_percentile(db_latencies, 95.0):.2f}ms"
        )

        # Verify SQL push-down RBAC returned the exact expected granted & discoverable sets.
        synth_ws_granted = [w for w in last_ws if w["workspace_id"].startswith("ws-scale-") and w["has_access"]]
        synth_ws_locked = [w for w in last_ws if w["workspace_id"].startswith("ws-scale-") and not w["has_access"]]
        assert len(synth_ws_granted) == expected_granted_ws
        assert all(w["is_discoverable"] for w in synth_ws_locked)

        synth_db_granted = [d for d in last_db if d["dashboard_id"].startswith("db-scale-") and d["has_access"]]
        synth_db_locked = [d for d in last_db if d["dashboard_id"].startswith("db-scale-") and not d["has_access"]]
        assert len(synth_db_granted) == expected_granted_db
        assert all(d["is_discoverable"] for d in synth_db_locked)

        # Verify granted-only (include_discoverable=False) path stays fast and omits locked items.
        t0 = time.perf_counter()
        granted_only_ws = list_authorized_workspaces(caller_groups, include_discoverable=False)
        granted_only_db = list_authorized_dashboards(caller_groups, include_discoverable=False)
        assert (time.perf_counter() - t0) * 1000.0 <= 200.0
        assert sum(1 for w in granted_only_ws if w["workspace_id"].startswith("ws-scale-")) == expected_granted_ws
        assert sum(1 for d in granted_only_db if d["dashboard_id"].startswith("db-scale-")) == expected_granted_db
        assert all(w["has_access"] for w in granted_only_ws)
        assert all(d["has_access"] for d in granted_only_db)

        # Verify empty-group sentinel path also stays fast and leaks zero private synthetic assets.
        t0 = time.perf_counter()
        empty_ws = list_authorized_workspaces([], include_discoverable=False)
        empty_elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert empty_elapsed_ms <= 100.0
        assert not any(w["workspace_id"].startswith("ws-scale-") for w in empty_ws)
    finally:
        reset_connections()


# ---------------------------------------------------------------------------
# 4. Frontend Bundle & In-Process Page Load Performance
# ---------------------------------------------------------------------------


def test_frontend_bundle_asset_budgets():
    """Verify compiled JS and CSS assets exist under ``frontend/dist/`` and stay within byte budgets."""
    app_js = FRONTEND_DIST / "assets" / "app.js"
    tokens_css = FRONTEND_DIST / "colors_and_type.css"
    portal_css = FRONTEND_DIST / "portal.css"

    for asset in (app_js, tokens_css, portal_css):
        assert asset.is_file(), f"Missing built frontend asset: {asset}"

    app_js_bytes = app_js.stat().st_size
    tokens_css_bytes = tokens_css.stat().st_size
    portal_css_bytes = portal_css.stat().st_size
    total_bytes = app_js_bytes + tokens_css_bytes + portal_css_bytes

    assert 1_000 < app_js_bytes <= 300_000, f"app.js size {app_js_bytes} bytes exceeded 300,000-byte budget"
    assert 500 < tokens_css_bytes <= 25_000, (
        f"colors_and_type.css size {tokens_css_bytes} bytes exceeded 25,000-byte budget"
    )
    assert 1_000 < portal_css_bytes <= 45_000, f"portal.css size {portal_css_bytes} bytes exceeded 45,000-byte budget"
    assert total_bytes <= 370_000, f"Total JS+CSS bundle {total_bytes} bytes exceeded 370,000-byte budget"


def test_frontend_inprocess_page_load_and_render_performance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Measure Playwright DOMContentLoaded, load, and interactive render via in-process ASGI routing."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("USER_DATA_PATH", str(tmp_path / "pw_perf_portal.duckdb"))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "missing_dict.duckdb"))
    monkeypatch.setenv("DD_API_URL", "")
    reset_connections()

    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        with TestClient(app) as tc:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                context = browser.new_context(viewport={"width": 1440, "height": 900})
                page = context.new_page()
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                def _route_to_asgi(route):
                    req = route.request
                    parsed = urlparse(req.url)
                    target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
                    headers = {
                        k: v
                        for k, v in req.headers.items()
                        if k.lower() not in ("host", "content-length")
                    }
                    resp = tc.request(
                        req.method,
                        target,
                        headers=headers,
                        content=req.post_data_buffer or b"",
                    )
                    resp_headers = {
                        k: v
                        for k, v in resp.headers.multi_items()
                        if k.lower() not in ("content-encoding", "transfer-encoding", "content-length", "set-cookie")
                    }
                    # Sync every Set-Cookie header (e.g. dd_portal_session + dd_csrf_token) into Chromium.
                    to_add = []
                    for raw_cookie in resp.headers.get_list("set-cookie"):
                        jar = SimpleCookie()
                        jar.load(raw_cookie)
                        for name, morsel in jar.items():
                            max_age = morsel["max-age"]
                            if max_age == "0" or (max_age and max_age.lstrip("-").isdigit() and int(max_age) <= 0):
                                context.clear_cookies(name=name)
                                continue
                            same_site = (morsel["samesite"] or "Lax").capitalize()
                            if same_site not in ("Strict", "Lax", "None"):
                                same_site = "Lax"
                            to_add.append(
                                {
                                    "name": name,
                                    "value": morsel.value,
                                    "domain": "portal.test",
                                    "path": morsel["path"] or "/",
                                    "httpOnly": bool(morsel["httponly"]),
                                    "secure": bool(morsel["secure"]),
                                    "sameSite": same_site,
                                }
                            )
                    if to_add:
                        context.add_cookies(to_add)
                    route.fulfill(status=resp.status_code, headers=resp_headers, body=resp.content)

                page.route("http://portal.test/**", _route_to_asgi)
                # Stub external Google Fonts stylesheets so offline/sandboxed runs stay deterministic.
                page.route(
                    "https://fonts.googleapis.com/**",
                    lambda route: route.fulfill(status=200, content_type="text/css", body=b""),
                )
                page.route(
                    "https://fonts.gstatic.com/**",
                    lambda route: route.fulfill(status=200, content_type="font/woff2", body=b""),
                )

                # 1. Measure cold initial document load + first React render (Sign-In shell)
                t0 = time.perf_counter()
                page.goto("http://portal.test/", wait_until="load")
                page.wait_for_selector("h1")
                initial_render_ms = (time.perf_counter() - t0) * 1000.0

                nav_timing = page.evaluate(
                    """() => {
                        const nav = performance.getEntriesByType('navigation')[0];
                        return {
                            dcl_ms: nav.domContentLoadedEventEnd - nav.fetchStart,
                            load_ms: nav.loadEventEnd - nav.fetchStart,
                            dom_interactive_ms: nav.domInteractive - nav.fetchStart,
                        };
                    }"""
                )

                assert nav_timing["dcl_ms"] <= 1_500.0, (
                    f"DOMContentLoaded exceeded 1,500ms budget: {nav_timing['dcl_ms']:.1f}ms"
                )
                assert nav_timing["load_ms"] <= 1_500.0, (
                    f"Page load event exceeded 1,500ms budget: {nav_timing['load_ms']:.1f}ms"
                )
                assert initial_render_ms <= 2_500.0, (
                    f"Initial Sign-In shell render exceeded 2,500ms budget: {initial_render_ms:.1f}ms"
                )

                # 2. Measure authenticated sign-in + bootstrap hydration + Home view render
                t_login = time.perf_counter()
                page.get_by_role("button", name="Sign in with Single Sign-On").click()
                page.wait_for_selector("text=Find the right report or metric definition.")
                bootstrap_render_ms = (time.perf_counter() - t_login) * 1000.0
                assert bootstrap_render_ms <= 2_500.0, (
                    f"Bootstrap hydration & Home render exceeded 2,500ms budget: {bootstrap_render_ms:.1f}ms"
                )

                # 3. Measure client-side tab switching latency
                t_tab = time.perf_counter()
                page.locator(".portal-nav button", has_text="Dashboards").click()
                page.wait_for_selector("text=Dashboards & workspaces")
                tab_switch_ms = (time.perf_counter() - t_tab) * 1000.0
                assert tab_switch_ms <= 1_000.0, (
                    f"Dashboards tab switch exceeded 1,000ms budget: {tab_switch_ms:.1f}ms"
                )

                browser.close()
    finally:
        reset_connections()

    assert page_errors == [], f"Uncaught page errors during performance test: {page_errors}"
    assert console_errors == [], f"Console errors during performance test: {console_errors}"

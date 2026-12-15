"""Regression tests for Data Portal performance optimizations."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import httpx

from src import db
from src.services import dd_client


def test_read_table_merged_uses_epoch_cache_and_invalidates_on_write(client):
    rt = db.get_runtime()
    with patch.object(rt.ro_db, "read_table_with_generation", wraps=rt.ro_db.read_table_with_generation) as mock_ro:
        first = db.read_table_merged("portal_workspaces")
        second = db.read_table_merged("portal_workspaces")
        assert first == second
        assert mock_ro.call_count == 1

        db.write_upsert(
            "portal_workspaces",
            {
                "workspace_id": "ws-perf",
                "name": "Perf Workspace",
                "description": "Cache test",
                "domain": "IT",
                "steward_email": "it@example.com",
                "pbi_workspace_guid": "00000000-0000-0000-0000-000000000099",
                "workspace_url": "https://app.powerbi.com/groups/perf",
                "is_discoverable": True,
                "sync_source": "curated",
            },
        )
        third = db.read_table_merged("portal_workspaces")
        assert any(row["workspace_id"] == "ws-perf" for row in third)
        assert mock_ro.call_count == 2


def test_dd_client_rechecks_live_reads_with_dynamic_pins_and_handles_403(monkeypatch):
    monkeypatch.setenv("DD_API_URL", "http://dd-api.local")
    calls = {"list": 0, "search": 0, "detail": 0}
    force_403 = {"flag": False}

    class FakeDDClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url, params=None, headers=None):
            if force_403["flag"]:
                return httpx.Response(403, request=httpx.Request("GET", url))
            if url.endswith("/api/v1/tables"):
                calls["list"] += 1
                return httpx.Response(
                    200,
                    json=[{"full_name": "cat.fin.t1", "catalog_name": "cat", "schema_name": "fin", "table_name": "t1"}],
                    request=httpx.Request("GET", url),
                )
            if url.endswith("/api/v1/search/datasets"):
                calls["search"] += 1
                return httpx.Response(
                    200,
                    json={"results": [{"full_name": "cat.fin.t1", "match_type": "Table"}], "total_count": 1},
                    request=httpx.Request("GET", url),
                )
            calls["detail"] += 1
            return httpx.Response(
                200,
                json={"full_name": "cat.fin.t1", "columns": []},
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(dd_client.httpx, "AsyncClient", lambda **_kw: FakeDDClient())

    async def _exercise():
        r1 = await dd_client.list_authorized_tables(["fin"], bearer_token="tok-1", pinned_ids=set())
        r2 = await dd_client.list_authorized_tables(["fin"], bearer_token="tok-1", pinned_ids={"cat.fin.t1"})
        assert r1[0]["is_pinned"] is False
        assert r2[0]["is_pinned"] is True
        assert calls["list"] == 2

        p1 = await dd_client.search_table_page("t1", ["fin"], bearer_token="tok-1", pinned_ids=set())
        p2 = await dd_client.search_table_page("t1", ["fin"], bearer_token="tok-1", pinned_ids={"cat.fin.t1"})
        assert p1.results[0]["is_pinned"] is False
        assert p2.results[0]["is_pinned"] is True
        assert calls["search"] == 2

        d1 = await dd_client.get_table_detail("cat.fin.t1", ["fin"], bearer_token="tok-1")
        d2 = await dd_client.get_table_detail("cat.fin.t1", ["fin"], bearer_token="tok-1")
        assert d1["full_name"] == d2["full_name"] == "cat.fin.t1"
        assert calls["detail"] == 2

        # Same token must reflect revoked access on every live read.
        force_403["flag"] = True
        assert await dd_client.list_authorized_tables(["fin"], bearer_token="tok-1") is None
        assert await dd_client.get_table_detail("cat.fin.t1", ["fin"], bearer_token="tok-1") is None

    asyncio.run(_exercise())


def test_render_portal_header_reuses_passed_theme_mode(monkeypatch):
    from platform_ui.theme import DEFAULT_BRAND_PROFILE
    from src.ui import chrome as portal_chrome

    get_mode_calls = {"n": 0}
    monkeypatch.setattr(
        portal_chrome,
        "get_theme_mode",
        lambda *_a, **_kw: get_mode_calls.__setitem__("n", get_mode_calls["n"] + 1) or "light",
    )
    monkeypatch.setattr(portal_chrome, "get_locale", lambda: "en")
    monkeypatch.setattr(
        portal_chrome,
        "render_header",
        lambda **_kw: {"signed_out": False, "locale": "en", "theme_mode": "dark", "tab": "overview"},
    )
    with patch.object(portal_chrome.st, "session_state", {"portal_tab": "overview"}):
        portal_chrome.render_portal_header(None, DEFAULT_BRAND_PROFILE, theme_mode="dark")

    assert get_mode_calls["n"] == 0


def test_portal_go_issues_single_hop_demo_handoff_and_records_telemetry(client, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from src.services import demo_handoff

    secret = "perf-key-" + ("x" * 32)
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET", secret)
    monkeypatch.setenv("DD_APP_URL", "http://localhost:8501")

    assert client.post("/api/v1/auth/mock-login", json={"persona": "finance"}).status_code == 200
    assert (
        client.put(
            "/api/v1/portal/theme",
            json={"theme_mode": "dark"},
            headers={"X-CSRF-Token": client.cookies.get("dd_csrf_token", "")},
        ).status_code
        == 200
    )

    resp_app = client.get(
        "/api/v1/portal/go?asset_type=app&asset_id=datadictionary",
        follow_redirects=False,
    )
    assert resp_app.status_code == 303
    assert resp_app.headers["cache-control"] == "no-store"
    assert resp_app.cookies.get("platform_theme_mode") == "dark"
    loc = urlsplit(resp_app.headers["location"])
    assert loc.netloc == "localhost:8501"
    qs = parse_qs(loc.query)
    assert "demo_handoff" in qs
    assert qs.get("theme") == ["dark"]

    redeem = client.post(
        f"{demo_handoff.HANDOFF_PATH}/redeem",
        json={"code": qs["demo_handoff"][0]},
        headers={"X-Demo-Handoff-Key": secret},
    )
    assert redeem.status_code == 200
    assert redeem.json()["persona"] == "finance"
    assert redeem.json()["table"] == ""

    resp_tbl = client.get(
        "/api/v1/portal/go?asset_type=table&asset_id=research_org.finance.encumbrances",
        follow_redirects=False,
    )
    assert resp_tbl.status_code == 303
    loc_tbl = urlsplit(resp_tbl.headers["location"])
    assert loc_tbl.netloc == "localhost:8501"
    qs_tbl = parse_qs(loc_tbl.query)
    redeem_tbl = client.post(
        f"{demo_handoff.HANDOFF_PATH}/redeem",
        json={"code": qs_tbl["demo_handoff"][0]},
        headers={"X-Demo-Handoff-Key": secret},
    )
    assert redeem_tbl.status_code == 200
    assert redeem_tbl.json()["table"] == "research_org.finance.encumbrances"

    prefs = db.read_table_merged("portal_preferences")
    assert any(
        r.get("asset_type") == "table"
        and r.get("asset_id") == "research_org.finance.encumbrances"
        and r.get("pref_type") == "recent"
        for r in prefs
    )
    events = db.read_table_merged("portal_events")
    assert any(r.get("event_type") == "dictionary_handoff" and r.get("asset_id") == "datadictionary" for r in events)


def test_online_search_rechecks_grant_for_same_bearer_and_page(monkeypatch):
    monkeypatch.setenv("DD_API_URL", "https://dictionary.internal")
    calls = []

    def respond(request):
        calls.append((request.headers["Authorization"], request.url))
        rows = [{"full_name": "cat.finance.private"}] if len(calls) == 1 else []
        return httpx.Response(200, json={"results": rows, "total_count": len(rows)})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond)))

    async def exercise():
        async def search():
            return await dd_client.search_table_page("private", ["finance"], bearer_token="same-token")

        assert (await search()).total_count == 1
        after = await search()
        assert after.total_count == 0 and after.results == []
        assert len(calls) == 2 and calls[0] == calls[1]

    asyncio.run(exercise())


def test_search_catalog_batches_reads_and_applies_grant_changes(client):
    rt = db.get_runtime()
    grant = {"perm_id": "test-batch-grant", "asset_type": "workspace",
             "asset_id": "test-batch-workspace", "principal": "test-batch-group"}
    key = ("workspace", grant["asset_id"])
    db.write_upsert("portal_permissions", grant)
    with patch.object(rt.redis, "pipeline", wraps=rt.redis.pipeline) as pipeline:
        first = db.read_search_catalog()
        assert first.permissions[key] == [grant["principal"]]
        assert pipeline.call_count == 1
    db.write_delete("portal_permissions", grant["perm_id"])
    with patch.object(rt.ro_db, "read_table", wraps=rt.ro_db.read_table) as read:
        assert key not in db.read_search_catalog().permissions
        assert not read.called
    rt.ro_db.swap_snapshot(rt.snapshot_path)
    with patch.object(rt.ro_db, "read_table", wraps=rt.ro_db.read_table) as read:
        assert key not in db.read_search_catalog().permissions
        assert read.call_count == 4


def test_write_during_merged_read_does_not_poison_next_read(client, monkeypatch):
    rt = db.get_runtime()
    original = rt.outbox.read_merged
    grant = {"perm_id": "concurrent", "asset_type": "workspace",
             "asset_id": "test-ws", "principal": "test-group"}
    db.write_upsert("portal_permissions", grant)

    def revoke_after_read(*args, **kwargs):
        rows = original(*args, **kwargs)
        db.write_delete("portal_permissions", grant["perm_id"])
        return rows

    with monkeypatch.context() as scoped:
        scoped.setattr(rt.outbox, "read_merged", revoke_after_read)
        assert grant in db.read_table_merged("portal_permissions")
    assert grant not in db.read_table_merged("portal_permissions")

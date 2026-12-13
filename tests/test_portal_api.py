from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.db import read_table_merged
from src.services.analytics import get_utilization_insights, record_event


def test_unified_search_and_zero_result_tracking(client):
    res = client.get(
        "/api/v1/portal/search?q=grant",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert res.status_code == 200
    data = res.json()
    assert any(d["dashboard_id"] == "db-budget-variance" for d in data["dashboards"])
    assert any(t["full_name"] == "research_org.finance.grant_awards" for t in data["tables"])

    # Searching HR-only term as Finance returns 0 and logs a zero-result gap
    zero = client.get(
        "/api/v1/portal/search?q=compensation_bands",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert zero.status_code == 200
    assert zero.json()["total_count"] == 0

    analytics = client.get(
        "/api/v1/admin/analytics",
        headers={"Authorization": "Bearer mock-admin"},
    ).json()
    zero_queries = {z["query"] for z in analytics["zero_result_queries"]}
    assert "compensation_bands" in zero_queries


def test_search_gaps_group_queries_and_count_successes_in_the_selected_window(client, monkeypatch):
    now = datetime.now(timezone.utc)
    baseline = get_utilization_insights(days=7)["summary"]
    samples = [
        ("Unmapped   Spend", 0, now - timedelta(days=1)),
        ("unmapped spend", 0, now - timedelta(days=3)),
        ("UNMAPPED SPEND", 4, now - timedelta(days=2)),
        ("unmapped spend", 0, now - timedelta(days=10)),
        ("unmapped spend", None, now - timedelta(days=1)),
    ]
    for query, count, timestamp in samples:
        monkeypatch.setattr("src.services.analytics._utc_iso", lambda: timestamp.isoformat())
        record_event("oid", "internal@example.test", "Finance", [], "search", query_text=query, results_count=count)

    recent = get_utilization_insights(days=7)
    gap = next(row for row in recent["zero_result_queries"] if row["query"] == "Unmapped Spend")
    assert (gap["search_count"], gap["total_searches"]) == (2, 3)
    assert gap["last_seen"] == (now - timedelta(days=1)).isoformat()
    assert recent["summary"]["total_searches"] == baseline["total_searches"] + 3
    assert recent["summary"]["zero_result_searches"] == baseline["zero_result_searches"] + 2
    old = next(row for row in get_utilization_insights(days=30)["zero_result_queries"] if row["query"] == "Unmapped Spend")
    assert (old["search_count"], old["total_searches"]) == (3, 4)
    assert "internal@example.test" not in str(old)


def test_unavailable_dictionary_is_not_counted_as_a_failed_search(client, monkeypatch):
    async def unavailable(*_args, **kwargs):
        return None

    monkeypatch.setattr("src.routers.portal.search_table_page", unavailable)
    before = get_utilization_insights()["summary"]["total_searches"]
    response = client.get("/api/v1/portal/search?q=missing", headers={"Authorization": "Bearer mock-finance"})
    assert response.status_code == 200
    assert response.json()["total_count"] == 0
    assert response.json()["dictionary_catalog_available"] is False
    assert get_utilization_insights()["summary"]["total_searches"] == before


def test_guided_assistant_recommendations(client):
    res = client.post(
        "/api/v1/portal/assistant",
        headers={"Authorization": "Bearer mock-finance"},
        json={
            "intent": "kpi_dashboard",
            "domain": "Finance",
            "question": "Where can I inspect grant awards and encumbrance budget variance?",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert any(d["dashboard_id"] == "db-budget-variance" for d in body["dashboards"])
    assert any(t["full_name"] == "research_org.finance.grant_awards" for t in body["tables"])
    assert any(s["steward_email"] == "finance.steward@research-org.ca" for s in body["stewards"])


def test_personalization_pins_and_recents(client):
    headers = {"Authorization": "Bearer mock-research"}

    add_pin = client.post(
        "/api/v1/portal/preferences",
        headers=headers,
        json={"asset_type": "dashboard", "asset_id": "db-experiment-velocity", "pref_type": "pin"},
    )
    assert add_pin.status_code == 200
    pins = add_pin.json()["pinned_items"]
    assert any(p["asset_id"] == "db-experiment-velocity" for p in pins)

    # Opening a dashboard logs recent + telemetry
    ev = client.post(
        "/api/v1/portal/events",
        headers=headers,
        json={"event_type": "dashboard_open", "asset_type": "dashboard", "asset_id": "db-experiment-velocity"},
    )
    assert ev.status_code == 200

    boot = client.get("/api/v1/portal/bootstrap", headers=headers).json()
    assert any(r["asset_id"] == "db-experiment-velocity" for r in boot["recent_items"])

    del_pin = client.delete(
        "/api/v1/portal/preferences?asset_type=dashboard&asset_id=db-experiment-velocity&pref_type=pin",
        headers=headers,
    )
    assert del_pin.status_code == 200
    assert not any(p["asset_id"] == "db-experiment-velocity" for p in del_pin.json()["pinned_items"])


def test_access_request_workflow(client):
    headers = {"Authorization": "Bearer mock-finance"}
    req = client.post(
        "/api/v1/portal/access-requests",
        headers=headers,
        json={
            "asset_type": "workspace",
            "asset_id": "ws-people-culture",
            "justification": "Need aggregated headcount count for annual budget planning.",
        },
    )
    assert req.status_code == 201
    created = req.json()
    assert created["status"] == "pending"
    assert created["steward_email"] == "hr.steward@research-org.ca"

    mine = client.get("/api/v1/portal/access-requests/mine", headers=headers).json()
    assert any(r["request_id"] == created["request_id"] for r in mine)

    # Hidden (is_discoverable=False) workspaces cannot be targeted by access requests
    hidden = client.post(
        "/api/v1/portal/access-requests",
        headers=headers,
        json={
            "asset_type": "workspace",
            "asset_id": "ws-platform-finops",
            "justification": "Probing hidden workspace existence.",
        },
    )
    assert hidden.status_code == 404


def test_dashboards_workspace_filter_and_simulation_telemetry_suppression(client):
    fin_headers = {"Authorization": "Bearer mock-finance"}

    filtered = client.get(
        "/api/v1/portal/dashboards?workspace_id=ws-finance-treasury",
        headers=fin_headers,
    )
    assert filtered.status_code == 200
    fin_dbs = filtered.json()
    assert len(fin_dbs) >= 1
    assert all(d["workspace_id"] == "ws-finance-treasury" for d in fin_dbs)

    unauthorized_ws = client.get(
        "/api/v1/portal/dashboards?workspace_id=ws-people-culture",
        headers=fin_headers,
    )
    assert unauthorized_ws.status_code == 200
    assert unauthorized_ws.json() == []

    # Admin actions under X-Simulate-Groups must not write telemetry events or recents
    events_before = len(read_table_merged("portal_events"))
    admin_headers = {"Authorization": "Bearer mock-admin"}
    boot_before = client.get("/api/v1/portal/bootstrap", headers=admin_headers).json()
    recents_before = {(r["asset_type"], r["asset_id"]) for r in boot_before["recent_items"]}

    sim_headers = {
        "Authorization": "Bearer mock-admin",
        "X-Simulate-Groups": "finance_group",
    }
    ev = client.post(
        "/api/v1/portal/events",
        headers=sim_headers,
        json={"event_type": "dashboard_open", "asset_type": "dashboard", "asset_id": "db-budget-variance"},
    )
    assert ev.status_code == 200
    assert ev.json() == {"status": "ignored_during_simulation"}

    assert client.get("/api/v1/portal/search?q=grant", headers=sim_headers).status_code == 200
    assert (
        client.post(
            "/api/v1/portal/assistant",
            headers=sim_headers,
            json={"intent": "kpi_dashboard", "question": "budget variance"},
        ).status_code
        == 200
    )

    events_after = len(read_table_merged("portal_events"))
    assert events_after == events_before

    boot_after = client.get("/api/v1/portal/bootstrap", headers=admin_headers).json()
    recents_after = {(r["asset_type"], r["asset_id"]) for r in boot_after["recent_items"]}
    assert recents_after == recents_before

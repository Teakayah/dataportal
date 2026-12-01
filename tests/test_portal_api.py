from __future__ import annotations

from src.db import get_connection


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
    conn = get_connection()
    events_before = conn.execute("SELECT COUNT(*) FROM user_data.portal_events").fetchone()[0]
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

    events_after = conn.execute("SELECT COUNT(*) FROM user_data.portal_events").fetchone()[0]
    assert events_after == events_before

    boot_after = client.get("/api/v1/portal/bootstrap", headers=admin_headers).json()
    recents_after = {(r["asset_type"], r["asset_id"]) for r in boot_after["recent_items"]}
    assert recents_after == recents_before

from __future__ import annotations


def test_unified_search_and_zero_result_tracking(client):
    res = client.get(
        "/api/v1/portal/search?q=ltv",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert res.status_code == 200
    data = res.json()
    assert any(d["dashboard_id"] == "db-customer-ltv" for d in data["dashboards"])
    assert any(t["full_name"] == "main.sales.customer_ltv" for t in data["tables"])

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
            "question": "Where can I inspect operating margin and budget variance?",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert any(d["dashboard_id"] == "db-budget-variance" for d in body["dashboards"])
    assert any(t["full_name"] == "main.finance.budget_variance" for t in body["tables"])
    assert any(s["steward_email"] == "chloe.ouellet@acme.com" for s in body["stewards"])


def test_personalization_pins_and_recents(client):
    headers = {"Authorization": "Bearer mock-sales"}

    add_pin = client.post(
        "/api/v1/portal/preferences",
        headers=headers,
        json={"asset_type": "dashboard", "asset_id": "db-order-funnel", "pref_type": "pin"},
    )
    assert add_pin.status_code == 200
    pins = add_pin.json()["pinned_items"]
    assert any(p["asset_id"] == "db-order-funnel" for p in pins)

    # Opening a dashboard logs recent + telemetry
    ev = client.post(
        "/api/v1/portal/events",
        headers=headers,
        json={"event_type": "dashboard_open", "asset_type": "dashboard", "asset_id": "db-order-funnel"},
    )
    assert ev.status_code == 200

    boot = client.get("/api/v1/portal/bootstrap", headers=headers).json()
    assert any(r["asset_id"] == "db-order-funnel" for r in boot["recent_items"])

    del_pin = client.delete(
        "/api/v1/portal/preferences?asset_type=dashboard&asset_id=db-order-funnel&pref_type=pin",
        headers=headers,
    )
    assert del_pin.status_code == 200
    assert not any(p["asset_id"] == "db-order-funnel" for p in del_pin.json()["pinned_items"])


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
    assert created["steward_email"] == "sophie.tremblay@acme.com"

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

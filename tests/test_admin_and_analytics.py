from __future__ import annotations

from src.db import get_connection


def test_non_admin_blocked_from_admin_endpoints(client):
    for method, path in [
        ("GET", "/api/v1/admin/analytics"),
        ("POST", "/api/v1/admin/pbi-sync"),
        ("POST", "/api/v1/admin/sync-utilization"),
        ("GET", "/api/v1/admin/access-requests"),
    ]:
        resp = client.request(
            method,
            path,
            headers={"Authorization": "Bearer mock-finance"},
        )
        assert resp.status_code == 403


def test_admin_catalog_crud_and_access_approval(client):
    admin_headers = {"Authorization": "Bearer mock-admin"}

    # Create workspace & dashboard gated to research_group
    ws_resp = client.post(
        "/api/v1/admin/workspaces",
        headers=admin_headers,
        json={
            "name": "ESG Sustainability Hub",
            "description": "Scope 1-3 emissions and energy metrics.",
            "domain": "Enterprise",
            "steward_email": "esg.steward@acme.com",
            "workspace_url": "https://app.powerbi.com/groups/esg-01",
            "is_discoverable": True,
            "groups": ["research_group"],
        },
    )
    assert ws_resp.status_code == 201
    ws_id = ws_resp.json()["workspace_id"]

    db_resp = client.post(
        "/api/v1/admin/dashboards",
        headers=admin_headers,
        json={
            "workspace_id": ws_id,
            "name": "Carbon Footprint 2026",
            "description": "Carbon footprint and emissions intensity tracker.",
            "domain": "Enterprise",
            "steward_email": "esg.steward@acme.com",
            "embed_or_deep_url": "https://app.powerbi.com/groups/esg-01/reports/c1",
            "is_featured": True,
            "is_discoverable": True,
            "linked_tables": ["main.enterprise.kpi_daily_summary"],
            "tags": ["ESG", "Carbon"],
            "groups": ["research_group"],
        },
    )
    assert db_resp.status_code == 201
    db_id = db_resp.json()["dashboard_id"]

    # Finance user cannot access it yet, submits access request
    fin_headers = {"Authorization": "Bearer mock-finance"}
    before = client.get("/api/v1/portal/dashboards", headers=fin_headers).json()
    assert not any(d["dashboard_id"] == db_id for d in before)

    req = client.post(
        "/api/v1/portal/access-requests",
        headers=fin_headers,
        json={
            "asset_type": "dashboard",
            "asset_id": db_id,
            "justification": "Need carbon numbers for ESG financial disclosure.",
        },
    ).json()

    # Admin approves and grants finance_group
    resolved = client.put(
        f"/api/v1/admin/access-requests/{req['request_id']}",
        headers=admin_headers,
        json={"status": "approved", "grant_group": "finance_group"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "approved"

    # Finance user now sees the dashboard immediately
    after = client.get("/api/v1/portal/dashboards", headers=fin_headers).json()
    assert any(d["dashboard_id"] == db_id for d in after)

    # Clean up dashboard and workspace
    assert client.delete(f"/api/v1/admin/dashboards/{db_id}", headers=admin_headers).status_code == 200
    assert client.delete(f"/api/v1/admin/workspaces/{ws_id}", headers=admin_headers).status_code == 200


def test_pbi_sync_and_databricks_utilization_sync(client):
    admin_headers = {"Authorization": "Bearer mock-admin"}

    pbi = client.post("/api/v1/admin/pbi-sync", headers=admin_headers)
    assert pbi.status_code == 200
    assert pbi.json()["workspaces_checked"] >= 6

    sync = client.post("/api/v1/admin/sync-utilization", headers=admin_headers)
    assert sync.status_code == 200
    sync_data = sync.json()
    assert sync_data["status"] == "pending"
    assert sync_data["pending_queue_depth"] >= 1

    # Confirm row persisted in user_data.pending_sync
    conn = get_connection()
    row = conn.execute(
        "SELECT entity_type, status FROM user_data.pending_sync WHERE sync_id = ?",
        [sync_data["sync_id"]],
    ).fetchone()
    assert row is not None
    assert row[0] == "portal_utilization_snapshot"
    assert row[1] == "pending"

    csv_resp = client.get("/api/v1/admin/analytics/export.csv", headers=admin_headers)
    assert csv_resp.status_code == 200
    assert "event_id,user_oid,user_email" in csv_resp.text

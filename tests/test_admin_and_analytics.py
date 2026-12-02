from __future__ import annotations

from src.db import read_table_merged


def test_non_admin_blocked_from_admin_endpoints(client):
    endpoints = [
        ("GET", "/api/v1/admin/analytics", None),
        ("GET", "/api/v1/admin/analytics/export.csv", None),
        ("POST", "/api/v1/admin/pbi-sync", None),
        ("POST", "/api/v1/admin/sync-utilization", None),
        (
            "POST",
            "/api/v1/admin/workspaces",
            {
                "name": "Blocked Workspace",
                "description": "Blocked non-admin write.",
                "domain": "Finance",
                "steward_email": "finance.steward@research-org.ca",
                "workspace_url": "https://app.powerbi.com/groups/blocked",
            },
        ),
        (
            "PUT",
            "/api/v1/admin/workspaces/ws-enterprise-kpis",
            {
                "name": "Blocked Workspace",
                "description": "Blocked non-admin write.",
                "domain": "Finance",
                "steward_email": "finance.steward@research-org.ca",
                "workspace_url": "https://app.powerbi.com/groups/blocked",
            },
        ),
        ("DELETE", "/api/v1/admin/workspaces/ws-enterprise-kpis", None),
        (
            "POST",
            "/api/v1/admin/dashboards",
            {
                "workspace_id": "ws-enterprise-kpis",
                "name": "Blocked Dashboard",
                "description": "Blocked non-admin write.",
                "embed_or_deep_url": "https://app.powerbi.com/groups/blocked/reports/r1",
                "domain": "Finance",
                "steward_email": "finance.steward@research-org.ca",
            },
        ),
        (
            "PUT",
            "/api/v1/admin/dashboards/db-company-okr",
            {
                "workspace_id": "ws-enterprise-kpis",
                "name": "Blocked Dashboard",
                "description": "Blocked non-admin write.",
                "embed_or_deep_url": "https://app.powerbi.com/groups/blocked/reports/r1",
                "domain": "Finance",
                "steward_email": "finance.steward@research-org.ca",
            },
        ),
        ("DELETE", "/api/v1/admin/dashboards/db-company-okr", None),
        ("GET", "/api/v1/admin/announcements", None),
        (
            "POST",
            "/api/v1/admin/announcements",
            {
                "title": "Blocked Notice",
                "body": "Blocked non-admin announcement.",
                "category": "notice",
            },
        ),
        ("DELETE", "/api/v1/admin/announcements/ann-uc-sync", None),
        ("GET", "/api/v1/admin/access-requests", None),
        ("PUT", "/api/v1/admin/access-requests/req-seed-01", {"status": "approved"}),
    ]
    for method, path, payload in endpoints:
        resp = client.request(
            method,
            path,
            headers={"Authorization": "Bearer mock-finance"},
            json=payload,
        )
        assert resp.status_code == 403, f"Expected 403 for {method} {path}, got {resp.status_code}"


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
            "steward_email": "esg.steward@research-org.ca",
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
            "steward_email": "esg.steward@research-org.ca",
            "embed_or_deep_url": "https://app.powerbi.com/groups/esg-01/reports/c1",
            "is_featured": True,
            "is_discoverable": True,
            "linked_tables": ["research_org.research.research_areas"],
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
    assert pbi.json()["workspaces_checked"] >= 5

    sync = client.post("/api/v1/admin/sync-utilization", headers=admin_headers)
    assert sync.status_code == 200
    sync_data = sync.json()
    assert sync_data["status"] == "pending"
    assert sync_data["pending_queue_depth"] >= 1

    # Confirm row persisted in Redis write-behind overlay + stream:pending_sync
    rows = read_table_merged("portal_utilization_snapshots")
    match = next((r for r in rows if r["sync_id"] == sync_data["sync_id"]), None)
    assert match is not None
    assert match["entity_type"] == "portal_utilization_snapshot"
    assert match["status"] == "pending"

    csv_resp = client.get("/api/v1/admin/analytics/export.csv", headers=admin_headers)
    assert csv_resp.status_code == 200
    assert "event_id,user_oid,user_email" in csv_resp.text


def test_admin_update_delete_announcements_and_error_paths(client):
    admin_headers = {"Authorization": "Bearer mock-admin"}

    ws_resp = client.post(
        "/api/v1/admin/workspaces",
        headers=admin_headers,
        json={
            "name": "Ops Reliability Hub",
            "description": "Initial ops workspace description.",
            "domain": "IT",
            "steward_email": "ops@research-org.ca",
            "workspace_url": "https://app.powerbi.com/groups/ops-01",
            "groups": ["it_group"],
        },
    )
    assert ws_resp.status_code == 201
    ws_id = ws_resp.json()["workspace_id"]

    ws_put = client.put(
        f"/api/v1/admin/workspaces/{ws_id}",
        headers=admin_headers,
        json={
            "name": "Ops Reliability Hub v2",
            "description": "Updated ops workspace description.",
            "domain": "Operations",
            "steward_email": "ops-lead@research-org.ca",
            "workspace_url": "https://app.powerbi.com/groups/ops-02",
            "groups": ["it_group", "admin_group"],
        },
    )
    assert ws_put.status_code == 200
    assert ws_put.json()["name"] == "Ops Reliability Hub v2"
    assert ws_put.json()["domain"] == "Operations"

    db_resp = client.post(
        "/api/v1/admin/dashboards",
        headers=admin_headers,
        json={
            "workspace_id": ws_id,
            "name": "SLO Burn Rate",
            "description": "Latency and error budget tracking.",
            "domain": "Operations",
            "steward_email": "ops-lead@research-org.ca",
            "embed_or_deep_url": "https://app.powerbi.com/groups/ops-02/reports/slo-1",
            "linked_tables": ["research_org.it.cloud_resources"],
            "groups": ["it_group"],
        },
    )
    assert db_resp.status_code == 201
    db_id = db_resp.json()["dashboard_id"]

    db_put = client.put(
        f"/api/v1/admin/dashboards/{db_id}",
        headers=admin_headers,
        json={
            "workspace_id": ws_id,
            "name": "SLO Burn Rate v2",
            "description": "Updated error budget dashboard.",
            "domain": "Operations",
            "steward_email": "ops-lead@research-org.ca",
            "embed_or_deep_url": "https://app.powerbi.com/groups/ops-02/reports/slo-2",
            "linked_tables": ["research_org.it.cloud_resources"],
            "groups": ["it_group", "admin_group"],
        },
    )
    assert db_put.status_code == 200
    assert db_put.json()["name"] == "SLO Burn Rate v2"

    # Creating or updating a dashboard with a missing workspace fails with 400
    bad_db_post = client.post(
        "/api/v1/admin/dashboards",
        headers=admin_headers,
        json={
            "workspace_id": "ws-does-not-exist",
            "name": "Orphan Report",
            "description": "Should fail.",
            "domain": "Operations",
            "steward_email": "ops@research-org.ca",
            "embed_or_deep_url": "https://app.powerbi.com/groups/x/reports/y",
        },
    )
    assert bad_db_post.status_code == 400

    bad_db_put = client.put(
        f"/api/v1/admin/dashboards/{db_id}",
        headers=admin_headers,
        json={
            "workspace_id": "ws-does-not-exist",
            "name": "Orphan Update",
            "description": "Should fail.",
            "domain": "Operations",
            "steward_email": "ops@research-org.ca",
            "embed_or_deep_url": "https://app.powerbi.com/groups/x/reports/y",
        },
    )
    assert bad_db_put.status_code == 400

    # Announcements create + delete + repeat delete 404
    ann_post = client.post(
        "/api/v1/admin/announcements",
        headers=admin_headers,
        json={
            "title": "Planned SLO Upgrade",
            "body": "Upgrading metric calculations tonight.",
            "category": "maintenance",
            "target_groups": ["SELECT_ALL_USERS"],
        },
    )
    assert ann_post.status_code == 201
    ann_id = ann_post.json()["announcement_id"]
    assert client.delete(f"/api/v1/admin/announcements/{ann_id}", headers=admin_headers).status_code == 200
    assert client.delete(f"/api/v1/admin/announcements/{ann_id}", headers=admin_headers).status_code == 404

    # Clean up and verify 404 on unknown deletes / request updates
    assert client.delete(f"/api/v1/admin/dashboards/{db_id}", headers=admin_headers).status_code == 200
    assert client.delete(f"/api/v1/admin/workspaces/{ws_id}", headers=admin_headers).status_code == 200
    assert client.delete("/api/v1/admin/dashboards/db-nonexistent", headers=admin_headers).status_code == 404
    assert client.delete("/api/v1/admin/workspaces/ws-nonexistent", headers=admin_headers).status_code == 404
    assert (
        client.put(
            "/api/v1/admin/access-requests/req-nonexistent",
            headers=admin_headers,
            json={"status": "rejected"},
        ).status_code
        == 404
    )

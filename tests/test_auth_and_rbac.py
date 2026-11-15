from __future__ import annotations


def test_unauthenticated_rejected(client):
    r = client.get("/api/v1/portal/bootstrap")
    assert r.status_code == 401

    r2 = client.get("/api/v1/admin/analytics")
    assert r2.status_code == 401


def test_pushdown_rbac_per_department(client):
    fin = client.get(
        "/api/v1/portal/bootstrap",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert fin.status_code == 200
    fin_data = fin.json()
    fin_ws = {w["workspace_id"] for w in fin_data["workspaces"]}
    fin_db = {d["dashboard_id"] for d in fin_data["dashboards"]}
    fin_tbl = {t["full_name"] for t in fin_data["tables"]}

    assert fin_ws == {"ws-enterprise-kpis", "ws-finance-treasury"}
    assert fin_data["available_groups"] == []
    assert "db-budget-variance" in fin_db
    assert "db-customer-ltv" in fin_db
    assert "db-workforce-headcount" not in fin_db
    assert "main.finance.budget_variance" in fin_tbl
    assert "main.hr.compensation_bands" not in fin_tbl

    adm = client.get(
        "/api/v1/portal/bootstrap",
        headers={"Authorization": "Bearer mock-admin"},
    )
    assert adm.status_code == 200
    assert "finance_group" in adm.json()["available_groups"]

    hr = client.get(
        "/api/v1/portal/bootstrap",
        headers={"Authorization": "Bearer mock-hr"},
    )
    assert hr.status_code == 200
    hr_data = hr.json()
    hr_ws = {w["workspace_id"] for w in hr_data["workspaces"]}
    hr_db = {d["dashboard_id"] for d in hr_data["dashboards"]}

    assert hr_ws == {"ws-enterprise-kpis", "ws-people-culture"}
    assert "db-workforce-headcount" in hr_db
    assert "db-budget-variance" not in hr_db


def test_discoverable_workspaces_and_hidden_assets(client):
    resp = client.get(
        "/api/v1/portal/workspaces?include_discoverable=true",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert resp.status_code == 200
    workspaces = {w["workspace_id"]: w for w in resp.json()}

    assert workspaces["ws-finance-treasury"]["has_access"] is True
    assert workspaces["ws-finance-treasury"]["access_status"] == "granted"

    # Discoverable restricted workspace is visible with access_status="discoverable" and scrubbed internals
    assert "ws-people-culture" in workspaces
    locked_ws = workspaces["ws-people-culture"]
    assert locked_ws["has_access"] is False
    assert locked_ws["access_status"] == "discoverable"
    assert locked_ws["pbi_workspace_guid"] == ""
    assert locked_ws["workspace_url"] == ""
    assert locked_ws["required_groups"] == []
    assert locked_ws["steward_email"] == "sophie.tremblay@acme.com"

    # Discoverable restricted dashboards also scrub URLs, GUIDs, linked_tables, and required_groups
    db_resp = client.get(
        "/api/v1/portal/dashboards?include_discoverable=true",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert db_resp.status_code == 200
    dashboards = {d["dashboard_id"]: d for d in db_resp.json()}
    locked_db = dashboards["db-workforce-headcount"]
    assert locked_db["has_access"] is False
    assert locked_db["pbi_report_guid"] == ""
    assert locked_db["embed_or_deep_url"] == ""
    assert locked_db["linked_tables"] == []
    assert locked_db["required_groups"] == []

    # Non-discoverable IT FinOps workspace remains strictly hidden
    assert "ws-platform-finops" not in workspaces


def test_table_inspection_enforces_rbac(client):
    ok = client.get(
        "/api/v1/portal/tables/main/finance/budget_variance",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert ok.status_code == 200
    assert ok.json()["full_name"] == "main.finance.budget_variance"
    assert len(ok.json()["columns"]) >= 3

    denied = client.get(
        "/api/v1/portal/tables/main/hr/compensation_bands",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert denied.status_code == 404


def test_admin_simulator_and_non_admin_rejection(client):
    sim = client.get(
        "/api/v1/portal/bootstrap",
        headers={
            "Authorization": "Bearer mock-admin",
            "X-Simulate-Groups": "hr_group",
        },
    )
    assert sim.status_code == 200
    sim_data = sim.json()
    assert sim_data["user"]["is_simulating"] is True
    assert sim_data["user"]["effective_groups"] == ["hr_group"]
    sim_ws = {w["workspace_id"] for w in sim_data["workspaces"]}
    assert sim_ws == {"ws-enterprise-kpis", "ws-people-culture"}

    # Non-admin (including it_group by default) attempting simulation header is blocked with 403
    for non_admin in ("mock-finance", "mock-it"):
        forbidden = client.get(
            "/api/v1/portal/bootstrap",
            headers={
                "Authorization": f"Bearer {non_admin}",
                "X-Simulate-Groups": "admin_group",
            },
        )
        assert forbidden.status_code == 403

    # it_group is not an admin under default ADMIN_GROUPS=admin_group
    assert (
        client.get(
            "/api/v1/admin/analytics",
            headers={"Authorization": "Bearer mock-it"},
        ).status_code
        == 403
    )

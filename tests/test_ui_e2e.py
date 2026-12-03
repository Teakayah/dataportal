"""End-to-end Streamlit AppTest UI journeys replacing legacy browser/Node tests."""
from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from src.db import (
    get_user_preferences,
    list_access_requests,
    list_all_known_groups,
    list_announcements_for_groups,
    list_authorized_workspaces,
    read_table_merged,
)
from src.services.admin_audit import list_admin_audit
from src.services.branding import get_active_brand_profile

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def test_signin_view_and_production_mock_gate(client, monkeypatch):
    """Dev mode renders mock personas; production suppresses mock personas cleanly."""
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception
    persona_keys = {b.key for b in at.button if b.key and b.key.startswith("platform_persona_")}
    assert {"platform_persona_finance", "platform_persona_admin"} <= persona_keys

    # Production environment disables mock auth even if ENABLE_MOCK_AUTH=true
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("TENANT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("CLIENT_ID", "22222222-2222-2222-2222-222222222222")
    at_prod = AppTest.from_file(APP_PATH, default_timeout=15)
    at_prod.run()
    assert not at_prod.exception
    prod_personas = [b for b in at_prod.button if b.key and b.key.startswith("platform_persona_")]
    assert prod_personas == []


def test_home_search_and_featured_definition_follow_real_navigation(client):
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()

    at.text_input[0].set_value("Encumbrances")
    submit = next(button for button in at.button if (button.key or "").startswith("FormSubmitter:portal_home_search-"))
    submit.click().run()
    assert at.session_state["portal_tab"] == "search"
    assert at.text_input(key="search_query_input").value == "Encumbrances"
    assert not at.exception

    at.button(key="platform_nav_overview").click().run()
    table = "research_org.finance.encumbrances"
    at.button(key=f"ov_linked_db-budget-variance_{table}").click().run()
    assert at.session_state["portal_selected_table"] == table
    assert at.session_state["portal_tab"] == "workspaces"
    assert table in [heading.value for heading in at.subheader]
    assert not at.exception


def test_end_to_end_finance_user_overview_workspaces_search_and_assistant(client):
    """Exercise Sign-in -> Overview -> Workspaces (discoverable + Request Access) -> Search -> Assistant -> Sign out."""
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    next(b for b in at.button if b.key == "platform_persona_finance").click().run()
    assert not at.exception
    assert at.session_state["portal_tab"] == "overview"
    assert not any(b.key == "platform_nav_admin" for b in at.button)
    assert not any(s.key == "portal_sim_select" for s in at.selectbox)

    # Pin a featured dashboard on Overview -> persists in Redis write-behind user preferences
    feat_pin_btn = next(b for b in at.button if b.key and b.key.startswith("ov_feat_pin_"))
    feat_pin_btn.click().run()
    assert not at.exception
    pins, _ = get_user_preferences("mock-oid-finance")
    assert len(pins) >= 1

    # Navigate to Dashboards & Workspaces, enable discoverable workspaces, request access to a restricted one
    next(b for b in at.button if b.key == "platform_nav_workspaces").click().run()
    assert not at.exception
    assert at.session_state["portal_tab"] == "workspaces"

    disc_toggle = next(tg for tg in at.toggle if tg.key == "ws_include_discoverable_toggle")
    disc_toggle.set_value(True).run()
    assert not at.exception

    req_btn = next(b for b in at.button if b.key and b.key.startswith("ws_req_"))
    req_btn.click().run()
    assert not at.exception
    assert at.session_state["portal_access_target"] is not None

    just_area = next(ta for ta in at.text_area if ta.key == "portal_access_justification")
    just_area.set_value("Need cross-functional portfolio context for Q4 financial planning.")
    # Form submit button inside portal_access_request_form
    submit_btn = next(b for b in at.button if "Request" in b.label or "Submit" in b.label)
    submit_btn.click().run()
    assert not at.exception
    reqs = list_access_requests(user_oid="mock-oid-finance")
    assert any(r["status"] == "pending" and "Q4 financial planning" in r["justification"] for r in reqs)

    # Inspect table definition panel from a dashboard with linked_tables
    inspect_btn = next(b for b in at.button if b.key and b.key.startswith("db_tbl_"))
    inspect_btn.click().run()
    assert not at.exception
    assert at.session_state["portal_selected_table"] is not None
    next(b for b in at.button if b.key == "ws_close_table_detail").click().run()
    assert at.session_state["portal_selected_table"] is None

    # Navigate to Unified Search and query "grant"
    next(b for b in at.button if b.key == "platform_nav_search").click().run()
    search_input = next(ti for ti in at.text_input if ti.key == "search_query_input")
    search_input.set_value("grant").run()
    assert not at.exception
    assert at.session_state["portal_search_query"] == "grant"
    assert any("grant" in str(m.value).lower() for m in at.markdown)

    # Navigate to Guided Helper and submit question
    next(b for b in at.button if b.key == "platform_nav_assistant").click().run()
    q_input = next(ta for ta in at.text_area if ta.key == "assistant_question_input")
    q_input.set_value("Where can I verify grant awards and encumbrances?")
    next(b for b in at.button if b.key == "assistant_submit_btn").click().run()
    assert not at.exception
    res = at.session_state["portal_assistant_result"]
    assert res is not None
    assert len(res["dashboards"]) >= 1 or len(res["tables"]) >= 1

    # Sign out returns cleanly to sign-in view
    next(b for b in at.button if b.key == "platform_sign_out").click().run()
    assert not at.exception
    assert at.session_state["portal_user_persona"] is None


def test_admin_role_simulator_and_telemetry_suppression(client):
    """Admin role simulator previews target group views while suppressing telemetry writes."""
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    next(b for b in at.button if b.key == "platform_persona_admin").click().run()
    assert not at.exception

    events_before = len(read_table_merged("portal_events"))

    sim_box = next(s for s in at.selectbox if s.key == "portal_sim_select")
    sim_box.select("finance_group").run()
    assert at.session_state["portal_simulated_groups"] == [
        "finance_group",
        "all_employees",
        "SELECT_ALL_USERS",
    ]

    next(b for b in at.button if b.key == "platform_nav_search").click().run()
    search_input = next(ti for ti in at.text_input if ti.key == "search_query_input")
    search_input.set_value("grant").run()
    assert not at.exception

    # Simulation must suppress telemetry writes
    events_after = len(read_table_merged("portal_events"))
    assert events_after == events_before

    next(b for b in at.button if b.key == "portal_sim_reset").click().run()
    assert at.session_state["portal_simulated_groups"] is None


def test_stewardship_admin_insights_catalog_and_branding_studio(client):
    """Non-admins see 403 on Admin view; admins manage Insights sync, Catalog/Notices, and Branding."""
    # Verify non-admin blocked from Admin route
    at_user = AppTest.from_file(APP_PATH, default_timeout=15)
    at_user.run()
    next(b for b in at_user.button if b.key == "platform_persona_finance").click().run()
    at_user.session_state["portal_tab"] = "admin"
    at_user.run()
    assert not at_user.exception
    assert len(at_user.error) >= 1

    # Admin walkthrough
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    next(b for b in at.button if b.key == "platform_persona_admin").click().run()
    next(b for b in at.button if b.key == "platform_nav_admin").click().run()
    assert not at.exception

    # 1. Insights subtab -> Databricks sync + Power BI sync triggers
    next(b for b in at.button if b.key == "admin_sync_dbx").click().run()
    assert not at.exception
    next(b for b in at.button if b.key == "admin_run_pbi_sync").click().run()
    assert not at.exception
    audits = list_admin_audit(limit=10)
    assert any(a["action"] == "sync_utilization" for a in audits)
    assert any(a["action"] == "pbi_sync" for a in audits)

    # 2. Catalog & Requests subtab -> publish an announcement & workspace
    next(b for b in at.button if b.key == "admin_subtab_catalog").click().run()
    assert not at.exception
    next(ti for ti in at.text_input if ti.key == "adm_ws_name").set_value("Legal Analytics Workspace")
    next(ti for ti in at.text_input if ti.key == "adm_ws_dom").set_value("Legal")
    next(ti for ti in at.text_input if ti.key == "adm_ws_desc").set_value("Curated legal portfolio workspace.")
    ws_save_btn = next(b for b in at.button if "Save workspace" in b.label)
    ws_save_btn.click().run()
    assert not at.exception
    all_ws = list_authorized_workspaces(list_all_known_groups(), include_discoverable=True)
    assert any(w["name"] == "Legal Analytics Workspace" for w in all_ws)

    next(ti for ti in at.text_input if ti.key == "adm_notice_title").set_value("Q4 Freeze Window")
    next(ta for ta in at.text_area if ta.key == "adm_notice_body").set_value("Year-end reporting freeze starts Friday.")
    notice_btn = next(b for b in at.button if "Publish notice" in b.label)
    notice_btn.click().run()
    assert not at.exception
    anns = list_announcements_for_groups(["SELECT_ALL_USERS"])
    assert any(a["title"] == "Q4 Freeze Window" for a in anns)

    # 3. Branding Studio subtab -> preview, publish, restore v1, reset
    next(b for b in at.button if b.key == "admin_subtab_branding").click().run()
    assert not at.exception
    next(ti for ti in at.text_input if ti.key == "brand_company_name").set_value("Northstar Analytics")
    next(b for b in at.button if b.key == "brand_preview_btn").click().run()
    assert not at.exception
    assert at.session_state["portal_brand_preview"]["valid"] is True

    next(b for b in at.button if b.key == "brand_publish_btn").click().run()
    assert not at.exception
    published = get_active_brand_profile()
    assert published["company_name"] == "Northstar Analytics"
    assert published["version"] >= 2

    next(b for b in at.button if b.key == "brand_restore_1").click().run()
    assert not at.exception
    next(b for b in at.button if b.key == "brand_reset_btn").click().run()
    assert not at.exception

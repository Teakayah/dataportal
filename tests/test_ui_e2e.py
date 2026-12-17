"""End-to-end Streamlit AppTest UI journeys replacing legacy browser/Node tests."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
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
from src.services.dd_client import DatasetPage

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


def test_joint_demo_signin_renders_browser_login_form(client, monkeypatch, tmp_path):
    handoff_key = tmp_path / "handoff.key"
    handoff_key.write_text("x" * 48, encoding="utf-8")
    monkeypatch.delenv("DD_DEMO_HANDOFF_SECRET", raising=False)
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET_FILE", str(handoff_key))
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.query_params["open_dictionary"] = "1"
    at.query_params["table"] = "research_org.finance.revenue&expenses"
    at.run()

    assert not at.exception
    html = "\n".join(element.proto.body for element in at.get("html"))
    assert 'method="post" action="/api/v1/auth/demo-browser-login"' in html
    assert 'name="persona" value="admin"' in html
    assert 'name="persona" value="finance"' in html
    assert 'name="open_dictionary" value="1"' in html
    assert 'name="table" value="research_org.finance.revenue&amp;expenses"' in html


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
    assert at.session_state["portal_tab"] == "overview"
    assert table in [heading.value for heading in at.subheader]
    assert not at.exception
    at.button(key="ws_close_table_detail").click().run()
    assert at.session_state["portal_selected_table"] is None
    assert not at.exception


def test_workspace_filters_and_overview_favorites_stay_in_sync(client):
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()

    dashboard_id = "db-budget-variance"
    feature_pin = f"ov_feat_pin_{dashboard_id}"
    shelf_remove = f"pin_rm_dashboard_{dashboard_id}"
    assert at.button(key=feature_pin).label == "Pinned"
    at.button(key=shelf_remove).click().run()
    assert at.button(key=feature_pin).label == "Pin"
    assert not any(button.key == shelf_remove for button in at.button)
    at.button(key=feature_pin).click().run()
    assert at.button(key=feature_pin).label == "Pinned"
    assert any(button.key == shelf_remove for button in at.button)

    at.button(key="platform_nav_workspaces").click().run()
    at.toggle(key="ws_include_discoverable_toggle").set_value(True).run()
    at.button(key="ws_dom_pill_Finance").click().run()
    assert at.session_state["portal_domain_filter"] == "Finance"
    workspace_id = "ws-finance-treasury"
    at.button(key=f"ws_filt_{workspace_id}").click().run()
    assert at.session_state["portal_workspace_filter"] == workspace_id
    at.button(key="ws_clear_filter").click().run()
    assert at.session_state["portal_workspace_filter"] is None
    assert at.session_state["portal_domain_filter"] == "Finance"
    assert at.session_state["portal_tab"] == "workspaces"
    assert not at.exception


@pytest.mark.parametrize("catalog", [None, [], [{"full_name": "research_org.finance.encumbrances"}]])
def test_dashboard_links_require_current_dictionary_access(client, monkeypatch, catalog):
    load_catalog = AsyncMock(return_value=catalog)
    monkeypatch.setattr("src.ui.cards.list_authorized_tables", load_catalog)
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()

    overview_prefix = "ov_linked_db-budget-variance_"
    overview_keys = {button.key for button in at.button if (button.key or "").startswith(overview_prefix)}
    assert overview_keys == ({f"{overview_prefix}research_org.finance.encumbrances"} if catalog else set())
    load_catalog.assert_awaited_once()

    load_links = AsyncMock(return_value={row["full_name"] for row in catalog or []})
    monkeypatch.setattr("src.ui.cards.authorized_link_names", load_links)
    load_catalog.reset_mock()
    at.button(key="platform_nav_workspaces").click().run()
    workspace_prefix = "db_tbl_db-budget-variance"
    workspace_keys = {button.key for button in at.button if (button.key or "").startswith(workspace_prefix)}
    assert workspace_keys == ({f"{workspace_prefix}_2"} if catalog else set())
    load_catalog.assert_not_awaited()
    load_links.assert_awaited_once()
    assert "research_org.finance.encumbrances" in load_links.await_args.args[1]

    if catalog:
        load_links.return_value = set()
        at.button(key=f"{workspace_prefix}_2").click().run()
        assert at.session_state["portal_selected_table"] is None
        assert not any((button.key or "").startswith(workspace_prefix) for button in at.button)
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
    submit_btn = next(
        b
        for b in at.button
        if (b.key or "").startswith("FormSubmitter:portal_access_request_form-") and "Submit" in b.label
    )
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


def test_tables_only_search_skips_power_bi_lookups(client):
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()
    at.button(key="platform_nav_search").click().run()
    at.text_input(key="search_query_input").set_value("encumbrance").run()
    at.button(key="search_scope_pill_tables").click().run()
    assert at.text_input(key="search_query_input").value == "encumbrance"
    assert at.session_state["portal_search_scope"] == "tables"

    with patch("src.ui.search.list_authorized_workspaces") as workspaces, patch(
        "src.ui.search.list_authorized_dashboards"
    ) as dashboards:
        at.text_input(key="search_query_input").set_value("encumbrance").run()

    assert not at.exception
    workspaces.assert_not_called()
    dashboards.assert_not_called()
    assert any(button.key == "srch_def_research_org.finance.encumbrances" for button in at.button)


def test_dataset_search_pages_and_counts_dictionary_results(client, monkeypatch):
    async def fetch_page(query, groups, *, offset, limit, **kwargs):
        assert "finance_group" in groups
        size = 28 if query.lower() == "revenue" else 1
        return DatasetPage([
            {"full_name": f"research_org.finance.revenue_{index}", "match_type": "Column", "name": "revenue_amount"}
            for index in range(offset, min(offset + limit, size))
        ], size)

    monkeypatch.setattr("src.ui.search.search_table_page", fetch_page)
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()
    at.button(key="platform_nav_search").click().run()
    at.button(key="search_scope_pill_tables").click().run()

    def visible_datasets():
        return [button.key for button in at.button if (button.key or "").startswith("srch_def_")]

    at.text_input(key="search_query_input").set_value("revenue").run()
    assert len(visible_datasets()) == 25
    assert any("1–25 of 28" in caption.value for caption in at.caption)
    assert any("Matching column · revenue_amount" == caption.value for caption in at.caption)
    at.button(key="search_dataset_next").click().run()
    assert visible_datasets() == [f"srch_def_research_org.finance.revenue_{index}" for index in range(25, 28)]
    assert any("26–28 of 28" in caption.value for caption in at.caption)
    at.text_input(key="search_query_input").set_value("new query").run()
    assert visible_datasets() == ["srch_def_research_org.finance.revenue_0"]
    assert not at.exception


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


def test_stewardship_admin_insights_and_catalog(client):
    """Non-admins see 403 on the Admin view and admins can manage Insights and Catalog."""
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

    assert not any(b.key == "admin_subtab_branding" for b in at.button)


def test_telemetry_fixes_redirect_and_admin_parity(client, monkeypatch):
    """Verify pin telemetry fix, search dedupe, tracked /go redirects, catalog CRUD delete, and Portal role gating."""
    # 1. Pinning on Overview must NOT emit dashboard_open events
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()
    pbi_before = [e for e in read_table_merged("portal_events") if e.get("event_type") == "dashboard_open"]
    feat_pin = next(b for b in at.button if b.key and b.key.startswith("ov_feat_pin_"))
    feat_pin.click().run()
    pbi_after = [e for e in read_table_merged("portal_events") if e.get("event_type") == "dashboard_open"]
    assert len(pbi_after) == len(pbi_before)

    # 2. Search telemetry deduplication across identical reruns
    at.button(key="platform_nav_search").click().run()
    at.text_input(key="search_query_input").set_value("grant").run()
    searches_after_first = [e for e in read_table_merged("portal_events") if e.get("event_type") == "search"]
    at.button(key="search_scope_pill_all").click().run()
    searches_after_rerun = [e for e in read_table_merged("portal_events") if e.get("event_type") == "search"]
    assert len(searches_after_rerun) == len(searches_after_first)

    # 3. In-place Definition dialog from Search keeps user on search tab
    def_btn = next(b for b in at.button if b.key and b.key.startswith("srch_def_"))
    def_btn.click().run()
    assert at.session_state["portal_tab"] == "search"
    assert at.session_state["portal_selected_table"] is not None
    at.button(key="ws_close_table_detail").click().run()
    assert at.session_state["portal_selected_table"] is None

    # 4. Zero-result search offers Guided Helper handoff
    at.text_input(key="search_query_input").set_value("nonexistent_metric_xyz_999").run()
    at.button(key="search_empty_assistant").click().run()
    assert at.session_state["portal_tab"] == "assistant"
    assert at.session_state["portal_assistant_question"] == "nonexistent_metric_xyz_999"

    # 5. Tracked redirect endpoint GET /api/v1/portal/go logs event + updates recents, never open-redirects
    headers = {"Authorization": "Bearer mock-finance"}
    resp = client.get(
        "/api/v1/portal/go?asset_type=dashboard&asset_id=db-budget-variance",
        headers=headers,
        follow_redirects=False,
    )
    assert resp.status_code == 302
    assert resp.headers["location"].startswith("https://")
    assert any(
        e.get("event_type") == "dashboard_open" and e.get("asset_id") == "db-budget-variance"
        for e in read_table_merged("portal_events")
    )
    bad_resp = client.get(
        "/api/v1/portal/go?asset_type=dashboard&asset_id=does-not-exist",
        headers=headers,
        follow_redirects=False,
    )
    assert bad_resp.status_code == 404

    # 6. Admin Catalog delete workspace & zero-result prefill to Catalog
    at_admin = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at_admin.button(key="platform_persona_admin").click().run()
    at_admin.button(key="platform_nav_admin").click().run()
    at_admin.button(key="admin_subtab_catalog").click().run()
    at_admin.text_input(key="adm_ws_name").set_value("Temp Delete Workspace")
    at_admin.text_input(key="adm_ws_dom").set_value("IT")
    at_admin.text_input(key="adm_ws_desc").set_value("To be deleted")
    next(b for b in at_admin.button if "Save workspace" in b.label).click().run()
    created_ws = next(
        w for w in list_authorized_workspaces(list_all_known_groups(), include_discoverable=True)
        if w["name"] == "Temp Delete Workspace"
    )
    at_admin.button(key=f"adm_del_ws_{created_ws['workspace_id']}").click().run()
    assert not any(
        w["workspace_id"] == created_ws["workspace_id"]
        for w in list_authorized_workspaces(list_all_known_groups(), include_discoverable=True)
    )

    # 7. Brand-only administrators do not gain Portal stewardship access.
    at_brand = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at_brand.session_state["portal_entra_user"] = {
        "oid": "brand-only-oid",
        "email": "brand.admin@research-org.ca",
        "name": "Brand Admin",
        "department": "Brand & Communications",
        "groups": ["all_employees"],
        "roles": ["brand_administrator"],
    }
    at_brand.session_state["portal_tab"] = "admin"
    at_brand.run()
    assert not at_brand.exception
    admin_subtab_keys = {b.key for b in at_brand.button if b.key and b.key.startswith("admin_subtab_")}
    assert not admin_subtab_keys
    assert at_brand.error


def test_live_interaction_widget_sync_and_polish(client):
    """Click Assistant example chips, Search sample pills, Simulator multi-group pills, and Search gaps prefill."""
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_admin").click().run()
    assert not at.exception

    # 1. Sample topic chip on Search updates search_query_input without stale state
    at.button(key="platform_nav_search").click().run()
    at.button(key="search_sample_encumbrance").click().run()
    assert not at.exception
    assert at.text_input(key="search_query_input").value == "encumbrance"

    # 2. Second search from Overview updates existing search_query_input
    at.button(key="platform_nav_overview").click().run()
    at.text_input[0].set_value("grant")
    next(b for b in at.button if (b.key or "").startswith("FormSubmitter:portal_home_search-")).click().run()
    assert not at.exception
    assert at.session_state["portal_tab"] == "search"
    assert at.text_input(key="search_query_input").value == "grant"

    # 3. Clicking zero-result gap handoff & Assistant example chips must not crash or keep stale input
    at.text_input(key="search_query_input").set_value("missing_topic_for_helper").run()
    at.button(key="search_empty_assistant").click().run()
    assert not at.exception
    assert at.text_area(key="assistant_question_input").value == "missing_topic_for_helper"

    at.button(key="assistant_example_1").click().run()
    assert not at.exception
    assert "Grant awards" in at.text_area(key="assistant_question_input").value
    at.button(key="assistant_submit_btn").click().run()
    assert not at.exception
    assert at.session_state["portal_assistant_result"] is not None

    # 4. Multi-group Simulator toggle pill persists across reruns (not wiped by selectbox)
    at.button(key="sim_grp_pill_research_group").click().run()
    assert not at.exception
    assert at.session_state["portal_simulated_groups"] == ["research_group"]
    at.run()
    assert at.session_state["portal_simulated_groups"] == ["research_group"]
    at.button(key="portal_sim_reset").click().run()
    assert at.session_state["portal_simulated_groups"] is None

    # 5. Zero-result gap -> "+ Add catalog entry" prefills adm_db_name even after visiting Catalog once
    at.button(key="platform_nav_admin").click().run()
    at.button(key="admin_subtab_catalog").click().run()
    assert not at.exception
    at.button(key="admin_subtab_insights").click().run()
    from src.services.analytics import get_utilization_insights
    top_gap = get_utilization_insights(days=30)["zero_result_queries"][0]["query"]
    at.button(key="admin_view_search_gaps").click().run()
    assert at.session_state["portal_admin_subtab"] == "search_gaps"
    assert at.selectbox(key="admin_search_gaps_period").value == 30
    assert top_gap in "\n".join(el.proto.body for el in at.get("html"))
    at.selectbox(key="admin_search_gaps_period").select(7).run()
    assert at.selectbox(key="admin_gap_query").value == top_gap
    at.button(key="adm_gap_add").click().run()
    assert not at.exception
    assert at.session_state["portal_admin_subtab"] == "catalog"
    assert at.text_input(key="adm_db_name").value == top_gap



def test_theme_persists_across_signin_tabs_and_signout(client):
    """Selected theme must follow across Sign-In, every Portal tab, Admin, and Sign-Out."""
    def _assert_theme(app_test: AppTest, mode: str, expected_paper: str) -> None:
        assert not app_test.exception
        styles = "\n".join(m.value for m in app_test.markdown)
        assert f':root, :root[data-theme="{mode}"] {{\n  --paper: {expected_paper};' in styles
        other = "light" if mode == "dark" else "dark"
        assert f':root[data-theme="{other}"] {{' in styles
        html_dump = "\n".join(str(getattr(h.proto, "body", "")) for h in app_test.get("html"))
        assert f"platform_theme_mode={mode}" in html_dump

    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    assert not at.exception

    # Choose Dark on Sign-In and sign in -> must stay Dark on Overview
    at.button(key="platform_theme_dark").click().run()
    _assert_theme(at, "dark", "#161412")

    at.button(key="platform_persona_admin").click().run()
    _assert_theme(at, "dark", "#161412")

    # Navigate across every tab and back to Overview -> must remain Dark
    for nav_key in (
        "platform_nav_workspaces",
        "platform_nav_search",
        "platform_nav_assistant",
        "platform_nav_admin",
        "platform_nav_overview",
    ):
        at.button(key=nav_key).click().run()
        _assert_theme(at, "dark", "#161412")

    # Switch to Light on Overview, visit Workspaces, then Sign Out -> must stay Light
    at.button(key="platform_theme_light").click().run()
    _assert_theme(at, "light", "#FAF7F0")
    at.button(key="platform_nav_workspaces").click().run()
    _assert_theme(at, "light", "#FAF7F0")
    at.button(key="platform_sign_out").click().run()
    _assert_theme(at, "light", "#FAF7F0")


def test_app_title_consistent_across_signin_tabs_and_locales(client):
    """App title and page title must stay consistent across EN/FR, Sign-In, and Signed-In tabs."""
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    assert not at.exception

    def _html_dump() -> str:
        return "\n".join(str(getattr(h.proto, "body", "")) for h in at.get("html"))

    # EN Sign-In: consistent "Data Portal" in header, wordmark, <title>, and footer, with no "Home" pill
    en_signin_html = _html_dump()
    assert "<strong>Data Portal</strong>" in en_signin_html
    assert "platform-brand-pill" not in en_signin_html
    assert 'parentDoc.title = "Data Portal"' in en_signin_html
    assert "Power BI & Data Dictionary" not in en_signin_html
    assert "Data Portal — Your organization&#x27;s home" in en_signin_html

    # FR Sign-In: localized consistently as "Portail de données"
    at.button(key="platform_lang_fr").click().run()
    assert not at.exception
    fr_signin_html = _html_dump()
    assert "<strong>Portail de donn" in fr_signin_html
    assert "Portail de donn\\u00e9es" in fr_signin_html
    assert "Portail de données — L&#x27;espace central" in fr_signin_html

    # Signed-In EN: header home button label + "<Tab> — Data Portal"
    at.button(key="platform_lang_en").click().run()
    at.button(key="platform_persona_admin").click().run()
    assert not at.exception
    assert next(b for b in at.button if b.key == "platform_brand_home_btn").label == "Data Portal"
    assert "Home \\u2014 Data Portal" in _html_dump()

    at.button(key="platform_nav_workspaces").click().run()
    assert "Dashboards \\u2014 Data Portal" in _html_dump()

    # Signed-In FR: header home button label + "<Onglet> — Portail de données" + footer companion
    at.button(key="platform_lang_fr").click().run()
    assert not at.exception
    assert next(b for b in at.button if b.key == "platform_brand_home_btn").label == "Portail de données"
    fr_ws_html = _html_dump()
    assert "Tableaux de bord \\u2014 Portail de donn\\u00e9es" in fr_ws_html
    assert "Dictionnaire de données" in fr_ws_html


def test_guided_helper_goal_layouts_autorun_and_recovery(client):
    """Guided Helper adapts prompt, auto-runs on goal/chip switch, tailors result layouts, and offers recovery."""
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    at.button(key="platform_persona_finance").click().run()
    at.button(key="platform_nav_assistant").click().run()
    assert not at.exception

    # Default goal is kpi_dashboard: clicking suggestion chip 1 auto-runs lookup
    assert at.button(key="assistant_submit_btn").label == "Find matching reports"
    at.button(key="assistant_example_1").click().run()
    assert not at.exception
    res_kpi = at.session_state["portal_assistant_result"]
    assert res_kpi is not None and res_kpi["intent"] == "kpi_dashboard"

    # Switching Goal to table_definition auto-reruns and renders datasets first with primary Definition button
    at.button(key="assistant_intent_card_table_definition").click().run()
    assert not at.exception
    assert at.button(key="assistant_submit_btn").label == "Find metric definitions"
    res_def = at.session_state["portal_assistant_result"]
    assert res_def["intent"] == "table_definition"
    assert any(b.key.startswith("asst_def_tbl_") for b in at.button)

    # Switching Goal to lineage_trace renders connected lineage cards & source connectors
    at.button(key="assistant_intent_card_lineage_trace").click().run()
    assert not at.exception
    assert at.button(key="assistant_submit_btn").label == "Trace data lineage"
    html_dump = "\n".join(str(getattr(h.proto, "body", "")) for h in at.get("html"))
    assert "portal-lineage-connector" in html_dump

    # Switching Goal to access_help renders steward cards
    at.button(key="assistant_intent_card_access_help").click().run()
    assert not at.exception
    assert at.button(key="assistant_submit_btn").label == "Check access & stewards"
    res_acc = at.session_state["portal_assistant_result"]
    assert res_acc["intent"] == "access_help"
    assert len(res_acc["stewards"]) >= 1

    # Strict domain filter with non-matching query renders recovery actions -> click Search across all areas
    at.text_area(key="assistant_question_input").set_value("nonexistent_it_metric_999").run()
    at.button(key="assistant_dom_IT").click().run()
    assert not at.exception
    assert at.session_state["portal_assistant_result"]["domain"] == "IT"
    assert any(b.key == "assistant_recover_all_areas" for b in at.button)
    assert any(b.key == "assistant_recover_search" for b in at.button)
    at.button(key="assistant_recover_all_areas").click().run()
    assert not at.exception
    assert at.session_state["portal_assistant_domain"] == ""

    # Switching into French translates guidance & runs accented chip cleanly
    at.button(key="platform_lang_fr").click().run()
    at.button(key="assistant_intent_card_kpi_dashboard").click().run()
    at.button(key="assistant_example_1").click().run()
    assert not at.exception
    assert at.session_state["portal_assistant_result"]["dashboards"]
    assert "Ouvrez" in at.session_state["portal_assistant_result"]["summary"]

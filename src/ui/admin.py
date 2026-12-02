"""Stewardship Admin view: Utilization Insights, Catalog & Access Requests, and Branding Studio."""
from __future__ import annotations

import logging
import uuid

import streamlit as st
from platform_ui.chrome import render_status_card

from src.auth import AuthenticatedUser
from src.db import (
    create_announcement,
    delete_announcement,
    get_portal_status_metrics,
    list_access_requests,
    list_all_known_groups,
    list_announcements_for_groups,
    list_authorized_dashboards,
    list_authorized_workspaces,
    resolve_access_request,
    upsert_dashboard,
    upsert_workspace,
)
from src.services.admin_audit import record_admin_audit
from src.services.analytics import (
    enqueue_databricks_utilization_sync,
    export_events_csv,
    get_utilization_insights,
)
from src.services.branding import (
    ALLOWED_THEME_MODES,
    MAX_LOGO_BYTES,
    get_active_brand_profile,
    list_brand_profiles,
    preview_brand_profile,
    publish_brand_profile,
    reset_brand_profile,
    restore_brand_profile,
    save_brand_logo,
)
from src.services.pbi_sync import run_powerbi_sync
from src.ui.i18n import format_date_locale, format_number_locale, t
from src.ui.state import run_async


def _render_insights(user: AuthenticatedUser, *, locale: str) -> None:
    st.caption(t("admin.analytics_eyebrow", locale=locale, days=30))
    st.subheader(t("admin.analytics_title", locale=locale))

    status_info = get_portal_status_metrics()
    render_status_card(
        status_value="healthy",
        service_name="data-portal",
        watermark_iso=status_info.get("last_successful_sync_at"),
        locale=locale,
    )

    c_act1, c_act2, c_act3 = st.columns(3)
    with c_act1:
        csv_data = export_events_csv(days=30)
        st.download_button(
            t("admin.export_csv", locale=locale),
            data=csv_data,
            file_name="portal_utilization.csv",
            mime="text/csv",
            key="admin_export_csv",
        )
    with c_act2:
        if user.has_role("service_operator") and st.button(
            t("admin.sync_databricks", locale=locale), key="admin_sync_dbx"
        ):
            res = enqueue_databricks_utilization_sync(user.email)
            record_admin_audit(
                correlation_id=str(uuid.uuid4()),
                actor_email=user.email,
                actor_role=user.primary_admin_role,
                action="sync_utilization",
                resource="pending_sync:portal_utilization_snapshot",
                outcome="success",
                details={"sync_id": res["sync_id"]},
            )
            st.success(
                t(
                    "admin.sync_queued",
                    locale=locale,
                    sync_id=res["sync_id"],
                    depth=res["pending_queue_depth"],
                    target=res["target_table"],
                )
            )
    with c_act3:
        if user.has_role("service_operator") and st.button(
            t("admin.run_pbi_sync", locale=locale), key="admin_run_pbi_sync"
        ):
            res = run_async(run_powerbi_sync(user.email))
            record_admin_audit(
                correlation_id=str(uuid.uuid4()),
                actor_email=user.email,
                actor_role=user.primary_admin_role,
                action="pbi_sync",
                resource="catalog:powerbi",
                outcome="success",
                details={"sync_mode": res["sync_mode"]},
            )
            st.success(
                t(
                    "admin.pbi_sync_done",
                    locale=locale,
                    mode=res["sync_mode"],
                    workspaces=res["workspaces_checked"],
                    dashboards=res["dashboards_updated"],
                    timestamp=res["timestamp"],
                )
            )

    insights = get_utilization_insights(days=30)
    summary = insights["summary"]
    k1, k2, k3, k4 = st.columns(4)
    k1.metric(t("admin.kpi_dau_mau", locale=locale), f"{summary['dau']} / {summary['mau']}")
    k2.metric(t("admin.kpi_pbi_opens", locale=locale), format_number_locale(summary["pbi_opens"], locale=locale))
    k3.metric(
        t("admin.kpi_dd_handoffs", locale=locale),
        format_number_locale(summary["dictionary_handoffs"], locale=locale),
    )
    k4.metric(
        t("admin.kpi_zero_rate", locale=locale),
        f"{format_number_locale(summary['zero_result_rate_pct'], locale=locale, decimals=1)}%",
    )

    if insights["by_department"]:
        st.markdown(f"**{t('admin.dept_title', locale=locale)}**")
        st.dataframe(insights["by_department"], width="stretch", hide_index=True)

    if insights["top_assets"]:
        st.markdown(f"**{t('admin.top_assets_title', locale=locale)}**")
        st.dataframe(insights["top_assets"], width="stretch", hide_index=True)

    if insights["zero_result_queries"]:
        st.markdown(f"**{t('admin.gaps_title', locale=locale)}**")
        st.dataframe(insights["zero_result_queries"], width="stretch", hide_index=True)


def _render_catalog_and_requests(user: AuthenticatedUser, *, locale: str) -> None:
    st.subheader(t("admin.requests_title", locale=locale))
    requests = list_access_requests()
    all_groups = list_all_known_groups()

    for req in requests:
        with st.container(border=True):
            status_lbl = t(f"admin.status_{req['status']}", locale=locale)
            st.markdown(f"**{req['asset_name']}** · `{status_lbl}` · {req['user_email']}")
            st.write(req["justification"])
            if req["status"] == "pending" and user.has_role("access_approver"):
                rc1, rc2, rc3 = st.columns([3, 1, 1])
                grant_grp = rc1.selectbox(
                    t("admin.optional_group", locale=locale),
                    options=[""] + all_groups,
                    key=f"req_grp_{req['request_id']}",
                )
                if rc2.button(t("admin.approve", locale=locale), key=f"req_ok_{req['request_id']}", type="primary"):
                    resolve_access_request(
                        req["request_id"],
                        "approved",
                        user.email,
                        grant_group=grant_grp or None,
                    )
                    record_admin_audit(
                        correlation_id=str(uuid.uuid4()),
                        actor_email=user.email,
                        actor_role=user.primary_admin_role,
                        action="access_request_resolve",
                        resource=f"access_request:{req['request_id']}",
                        outcome="success",
                        details={"decision": "approved", "grant_group": grant_grp or None},
                    )
                    st.rerun()
                if rc3.button(t("admin.reject", locale=locale), key=f"req_no_{req['request_id']}"):
                    resolve_access_request(req["request_id"], "rejected", user.email)
                    record_admin_audit(
                        correlation_id=str(uuid.uuid4()),
                        actor_email=user.email,
                        actor_role=user.primary_admin_role,
                        action="access_request_resolve",
                        resource=f"access_request:{req['request_id']}",
                        outcome="success",
                        details={"decision": "rejected"},
                    )
                    st.rerun()

    if not user.is_admin:
        return

    st.divider()
    workspaces = list_authorized_workspaces(all_groups, include_discoverable=True)
    dashboards = list_authorized_dashboards(all_groups, include_discoverable=True)

    with st.expander(t("admin.add_workspace", locale=locale), expanded=False):
        with st.form("admin_add_ws_form"):
            ws_name = st.text_input(t("admin.ws_name", locale=locale), key="adm_ws_name")
            ws_domain = st.text_input(t("admin.db_domain", locale=locale), value="Enterprise", key="adm_ws_dom")
            ws_steward = st.text_input(t("admin.db_steward", locale=locale), value=user.email, key="adm_ws_steward")
            ws_desc = st.text_input(t("admin.db_desc", locale=locale), key="adm_ws_desc")
            ws_url = st.text_input(t("admin.ws_url", locale=locale), value="https://app.powerbi.com/groups/new", key="adm_ws_url")
            ws_groups = st.text_input(t("admin.ws_groups", locale=locale), value="SELECT_ALL_USERS", key="adm_ws_grps")
            ws_disc = st.checkbox(t("admin.ws_discoverable", locale=locale), value=True, key="adm_ws_disc")
            if st.form_submit_button(t("admin.save_workspace", locale=locale)):
                try:
                    upsert_workspace(
                        {
                            "name": ws_name.strip(),
                            "domain": ws_domain.strip(),
                            "steward_email": ws_steward.strip(),
                            "description": ws_desc.strip(),
                            "workspace_url": ws_url.strip(),
                            "groups": [g.strip() for g in ws_groups.split(",") if g.strip()],
                            "is_discoverable": ws_disc,
                        }
                    )
                    st.success(t("admin.workspace_saved", locale=locale))
                    st.rerun()
                except Exception as exc:
                    logging.getLogger(__name__).warning("Workspace save failed: %s", type(exc).__name__)
                    st.error(t("admin.workspace_save_failed", locale=locale))

    with st.expander(t("admin.add_dashboard", locale=locale), expanded=False):
        with st.form("admin_add_db_form"):
            ws_ids = [w["workspace_id"] for w in workspaces]
            db_ws = st.selectbox(t("admin.db_workspace", locale=locale), options=ws_ids, key="adm_db_ws")
            db_name = st.text_input(t("admin.db_name", locale=locale), key="adm_db_name")
            db_domain = st.text_input(t("admin.db_domain", locale=locale), value="Enterprise", key="adm_db_dom")
            db_steward = st.text_input(t("admin.db_steward", locale=locale), value=user.email, key="adm_db_steward")
            db_desc = st.text_input(t("admin.db_desc", locale=locale), key="adm_db_desc")
            db_url = st.text_input(t("admin.db_url", locale=locale), value="https://app.powerbi.com/reports/new", key="adm_db_url")
            db_groups = st.text_input(t("admin.db_groups", locale=locale), value="SELECT_ALL_USERS", key="adm_db_grps")
            db_tables = st.text_input(t("admin.db_tables", locale=locale), key="adm_db_tbls")
            db_feat = st.checkbox(t("admin.db_featured", locale=locale), value=False, key="adm_db_feat")
            if st.form_submit_button(t("admin.publish_dashboard", locale=locale)):
                try:
                    upsert_dashboard(
                        {
                            "workspace_id": db_ws,
                            "name": db_name.strip(),
                            "domain": db_domain.strip(),
                            "steward_email": db_steward.strip(),
                            "description": db_desc.strip(),
                            "embed_or_deep_url": db_url.strip(),
                            "groups": [g.strip() for g in db_groups.split(",") if g.strip()],
                            "linked_tables": [tb.strip() for tb in db_tables.split(",") if tb.strip()],
                            "is_featured": db_feat,
                        }
                    )
                    st.success(t("admin.dashboard_published", locale=locale))
                    st.rerun()
                except Exception as exc:
                    logging.getLogger(__name__).warning("Dashboard save failed: %s", type(exc).__name__)
                    st.error(t("admin.dashboard_save_failed", locale=locale))

    st.subheader(t("admin.dashboards_registered", locale=locale))
    st.dataframe(
        [{"dashboard_id": d["dashboard_id"], "name": d["name"], "domain": d["domain"]} for d in dashboards],
        width="stretch",
        hide_index=True,
    )

    st.subheader(t("admin.notices_title", locale=locale))
    with st.form("admin_notice_form"):
        n_title = st.text_input(t("admin.notice_title", locale=locale), key="adm_notice_title")
        n_cat = st.selectbox(
            t("admin.notice_category", locale=locale),
            options=["notice", "release", "maintenance"],
            key="adm_notice_cat",
        )
        n_body = st.text_area(t("admin.notice_body", locale=locale), key="adm_notice_body")
        n_groups = st.text_input(t("admin.notice_groups", locale=locale), value="SELECT_ALL_USERS", key="adm_notice_grps")
        if st.form_submit_button(t("admin.publish_notice", locale=locale)):
            if n_title.strip() and n_body.strip():
                create_announcement(
                    n_title.strip(),
                    n_body.strip(),
                    n_cat,
                    [g.strip() for g in n_groups.split(",") if g.strip()] or ["SELECT_ALL_USERS"],
                    user.email,
                )
                st.success(t("admin.notice_published", locale=locale))
                st.rerun()

    for ann in list_announcements_for_groups(all_groups):
        c1, c2 = st.columns([5, 1])
        c1.write(f"**{ann['title']}** ({ann['category']})")
        if c2.button(t("admin.delete_item", locale=locale, name=""), key=f"del_ann_{ann['announcement_id']}"):
            delete_announcement(ann["announcement_id"])
            st.rerun()


def _render_branding_studio(user: AuthenticatedUser, *, locale: str) -> None:
    st.caption(t("branding.eyebrow", locale=locale))
    st.subheader(t("branding.title", locale=locale))
    st.write(t("branding.subtitle", locale=locale))

    active = get_active_brand_profile()

    with st.expander(t("branding.logo_upload_title", locale=locale), expanded=False):
        st.caption(t("branding.logo_hint", locale=locale, url=active["logo_url"]))
        uploaded = st.file_uploader(
            t("branding.logo_file", locale=locale),
            type=["png", "jpg", "jpeg", "webp"],
            key="brand_logo_uploader",
        )
        alt_en = st.text_input(t("branding.logo_alt_en", locale=locale), value=active["logo_alt_en"], key="brand_logo_alt_en")
        alt_fr = st.text_input(t("branding.logo_alt_fr", locale=locale), value=active["logo_alt_fr"], key="brand_logo_alt_fr")
        if st.button(t("branding.upload_logo", locale=locale), key="brand_upload_logo_btn"):
            if uploaded is None:
                st.error(t("branding.logo_upload_failed", locale=locale))
            else:
                raw = uploaded.read(MAX_LOGO_BYTES + 1)
                try:
                    saved = save_brand_logo(raw, alt_en=alt_en, alt_fr=alt_fr, actor_email=user.email)
                    st.session_state["portal_uploaded_logo_url"] = saved["logo_url"]
                    st.success(t("branding.logo_uploaded", locale=locale, size=round(saved["size_bytes"] / 1024, 1)))
                except ValueError as exc:
                    logging.getLogger(__name__).warning("Logo upload failed: %s", type(exc).__name__)
                    st.error(t("branding.logo_upload_failed", locale=locale))

    company_name = st.text_input(
        t("branding.company_name", locale=locale),
        value=active["company_name"],
        key="brand_company_name",
    )
    default_theme = st.selectbox(
        t("branding.default_theme", locale=locale),
        options=sorted(ALLOWED_THEME_MODES),
        index=sorted(ALLOWED_THEME_MODES).index(active["default_theme_mode"]),
        key="brand_default_theme",
    )

    col_l, col_r = st.columns(2)
    with col_l:
        st.markdown(f"**{t('branding.light_palette', locale=locale)}**")
        l_paper = st.text_input(f"{t('branding.token_paper', locale=locale)} (light)", value=active["light_tokens"]["paper"], key="brand_l_paper")
        l_paper_deep = st.text_input(f"{t('branding.token_paper_deep', locale=locale)} (light)", value=active["light_tokens"]["paper_deep"], key="brand_l_paper_deep")
        l_ink = st.text_input(f"{t('branding.token_ink', locale=locale)} (light)", value=active["light_tokens"]["ink"], key="brand_l_ink")
        l_accent = st.text_input(f"{t('branding.token_accent', locale=locale)} (light)", value=active["light_tokens"]["accent"], key="brand_l_accent")
    with col_r:
        st.markdown(f"**{t('branding.dark_palette', locale=locale)}**")
        d_paper = st.text_input(f"{t('branding.token_paper', locale=locale)} (dark)", value=active["dark_tokens"]["paper"], key="brand_d_paper")
        d_paper_deep = st.text_input(f"{t('branding.token_paper_deep', locale=locale)} (dark)", value=active["dark_tokens"]["paper_deep"], key="brand_d_paper_deep")
        d_ink = st.text_input(f"{t('branding.token_ink', locale=locale)} (dark)", value=active["dark_tokens"]["ink"], key="brand_d_ink")
        d_accent = st.text_input(f"{t('branding.token_accent', locale=locale)} (dark)", value=active["dark_tokens"]["accent"], key="brand_d_accent")

    candidate_payload = {
        "company_name": company_name.strip(),
        "logo_url": st.session_state.get("portal_uploaded_logo_url") or active["logo_url"],
        "logo_alt_en": alt_en.strip(),
        "logo_alt_fr": alt_fr.strip(),
        "default_theme_mode": default_theme,
        "light_tokens": {"paper": l_paper, "paper_deep": l_paper_deep, "ink": l_ink, "accent": l_accent},
        "dark_tokens": {"paper": d_paper, "paper_deep": d_paper_deep, "ink": d_ink, "accent": d_accent},
    }

    b1, b2, b3 = st.columns(3)
    with b1:
        if st.button(t("branding.preview_btn", locale=locale), key="brand_preview_btn"):
            try:
                st.session_state["portal_brand_preview"] = preview_brand_profile(candidate_payload)
            except ValueError as exc:
                logging.getLogger(__name__).warning("Brand preview failed: %s", type(exc).__name__)
                st.error(t("branding.action_failed", locale=locale))
    with b2:
        if st.button(t("branding.publish_btn", locale=locale), key="brand_publish_btn", type="primary"):
            try:
                published = publish_brand_profile(candidate_payload, actor_email=user.email)
                record_admin_audit(
                    correlation_id=str(uuid.uuid4()),
                    actor_email=user.email,
                    actor_role=user.primary_admin_role,
                    action="brand_publish",
                    resource=f"brand:v{published['version']}",
                    outcome="success",
                    details={"version": published["version"], "company_name": published["company_name"]},
                )
                st.success(t("branding.published_msg", locale=locale, version=published["version"]))
                st.rerun()
            except ValueError as exc:
                logging.getLogger(__name__).warning("Brand publish failed: %s", type(exc).__name__)
                st.error(t("branding.action_failed", locale=locale))
    with b3:
        if st.button(t("branding.reset_btn", locale=locale), key="brand_reset_btn"):
            reset = reset_brand_profile(actor_email=user.email)
            record_admin_audit(
                correlation_id=str(uuid.uuid4()),
                actor_email=user.email,
                actor_role=user.primary_admin_role,
                action="brand_reset",
                resource=f"brand:v{reset['version']}",
                outcome="success",
                details={"version": reset["version"]},
            )
            st.success(t("branding.reset_msg", locale=locale, version=reset["version"]))
            st.rerun()

    prev = st.session_state.get("portal_brand_preview")
    if prev:
        st.markdown(f"**{t('branding.contrast_title', locale=locale)}**")
        if prev["valid"]:
            st.success(t("branding.preview_passed", locale=locale))
        else:
            st.error(t("branding.preview_failed", locale=locale))
        st.dataframe(prev["contrast_checks"], width="stretch", hide_index=True)

    st.divider()
    st.markdown(f"**{t('branding.history_title', locale=locale)}**")
    for prof in list_brand_profiles():
        h1, h2, h3 = st.columns([3, 2, 1])
        h1.write(f"v{prof['version']} — **{prof['company_name']}** ({prof['default_theme_mode']})")
        h2.caption(format_date_locale(prof["published_at"], locale=locale) if prof.get("published_at") else "")
        with h3:
            if prof["is_active"]:
                st.caption(f"`{t('branding.active_badge', locale=locale)}`")
            elif st.button(t("branding.restore_btn", locale=locale), key=f"brand_restore_{prof['version']}"):
                restored = restore_brand_profile(prof["version"], actor_email=user.email)
                if restored:
                    st.success(
                        t("branding.restored_msg", locale=locale, source=prof["version"], version=restored["version"])
                    )
                    st.rerun()


def render_admin(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Stewardship Admin area strictly gated on admin/scoped roles."""
    if not user.has_role("operations_viewer", "service_operator", "brand_administrator", "access_approver"):
        st.error(t("errors.http_403", locale=locale))
        return

    st.caption(t("admin.eyebrow", locale=locale))
    st.title(t("nav.admin", locale=locale))

    available_subtabs: list[tuple[str, str]] = [
        ("insights", t("admin.insights_tab", locale=locale)),
    ]
    if user.is_admin or user.has_role("access_approver"):
        available_subtabs.append(("catalog", t("admin.catalog_tab", locale=locale)))
    if user.has_role("brand_administrator"):
        available_subtabs.append(("branding", t("admin.branding_tab", locale=locale)))

    cur_sub = st.session_state.get("portal_admin_subtab", "insights")
    valid_ids = [sid for sid, _ in available_subtabs]
    if cur_sub not in valid_ids:
        cur_sub = valid_ids[0]

    scols = st.columns(len(available_subtabs))
    for idx, (sid, slabel) in enumerate(available_subtabs):
        with scols[idx]:
            if st.button(
                slabel,
                key=f"admin_subtab_{sid}",
                type="primary" if cur_sub == sid else "secondary",
            ):
                st.session_state["portal_admin_subtab"] = sid
                st.rerun()

    st.divider()
    if cur_sub == "insights":
        _render_insights(user, locale=locale)
    elif cur_sub == "catalog":
        _render_catalog_and_requests(user, locale=locale)
    elif cur_sub == "branding":
        _render_branding_studio(user, locale=locale)

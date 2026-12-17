"""Stewardship Admin view: Utilization Insights, Search Gaps, and Catalog & Access Requests."""
from __future__ import annotations

import logging
import uuid
from typing import Any

import streamlit as st
from platform_ui.chrome import render_status_card
from platform_ui.components import (
    badge_html,
    render_bar_list,
    render_editorial_table,
    render_eyebrow,
    render_kpi_strip,
    render_notice_strip,
    render_section_header,
)
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.db import (
    create_announcement,
    delete_announcement,
    delete_dashboard,
    delete_workspace,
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
from src.services.pbi_sync import run_powerbi_sync
from src.ui.fragments import Refresh, render_guarded_fragment
from src.ui.i18n import (
    format_date_locale,
    format_department,
    format_domain,
    format_group_list,
    format_group_name,
    format_number_locale,
    format_percent_locale,
    format_table_title,
    t,
)
from src.ui.state import run_async

def _render_insights_toolbar(user: AuthenticatedUser, *, locale: str) -> None:
    """Render refresh, CSV export, and operator sync actions."""
    with st.container(horizontal=True, gap="small"):
        st.button(t("admin.refresh", locale=locale), key="admin_refresh_insights", icon=material_icon("refresh"))
        if user.is_admin:
            csv_data = export_events_csv(days=30)
            st.download_button(
                t("admin.export_csv", locale=locale),
                data=csv_data,
                file_name="portal_utilization.csv",
                mime="text/csv",
                key="admin_export_csv",
                icon=material_icon("download"),
            )
        if user.has_role("service_operator") and st.button(
            t("admin.sync_databricks", locale=locale),
            key="admin_sync_dbx",
            type="primary",
            icon=material_icon("db"),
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
        if user.has_role("service_operator") and st.button(
            t("admin.run_pbi_sync", locale=locale),
            key="admin_run_pbi_sync",
            icon=material_icon("sync"),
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


def _render_insights_kpis(summary: dict[str, Any], *, locale: str) -> None:
    """Render summary KPI strip for 30-day utilization metrics."""
    render_kpi_strip(
        [
            {
                "eyebrow": t("admin.kpi_dau_mau", locale=locale),
                "value": format_number_locale(int(summary["dau"]), locale=locale),
                "suffix": f"/ {format_number_locale(int(summary['mau']), locale=locale)}",
                "meta": t("admin.kpi_wau_active", locale=locale, wau=format_number_locale(int(summary.get("wau") or 0), locale=locale)),
            },
            {
                "eyebrow": t("admin.kpi_pbi_opens", locale=locale),
                "value": format_number_locale(int(summary["pbi_opens"]), locale=locale),
                "meta": t("admin.kpi_total_events", locale=locale, count=format_number_locale(int(summary.get("total_events") or 0), locale=locale)),
            },
            {
                "eyebrow": t("admin.kpi_dd_handoffs", locale=locale),
                "value": format_number_locale(int(summary["dictionary_handoffs"]), locale=locale),
                "meta": t("admin.kpi_tables_inspected", locale=locale),
            },
            {
                "eyebrow": t("admin.kpi_zero_rate", locale=locale),
                "value": format_percent_locale(float(summary["zero_result_rate_pct"]), locale=locale),
                "meta": t(
                    "admin.kpi_zero_of_total",
                    locale=locale,
                    zero=format_number_locale(int(summary.get("zero_result_searches") or 0), locale=locale),
                    total=format_number_locale(int(summary.get("total_searches") or 0), locale=locale),
                ),
            },
            {
                "eyebrow": t("admin.kpi_pending_queues", locale=locale),
                "value": format_number_locale(int(summary.get("pending_access_requests") or 0), locale=locale),
                "meta": t(
                    "admin.kpi_databricks_queue",
                    locale=locale,
                    count=format_number_locale(int(summary.get("pending_databricks_sync") or 0), locale=locale),
                ),
            },
        ]
    )


def _render_insights_breakdowns(insights: dict[str, Any], *, locale: str) -> None:
    """Render daily trend chart, department breakdown, and top assets table."""
    daily_trend = insights.get("daily_trend") or []
    if daily_trend:
        render_eyebrow(t("admin.analytics_eyebrow", locale=locale, days=format_number_locale(14, locale=locale)))
        chart_rows = {
            row["day"]: {
                t("admin.kpi_pbi_opens", locale=locale): int(row.get("pbi_opens") or 0),
                t("admin.kpi_dd_handoffs", locale=locale): int(row.get("dd_handoffs") or 0),
            }
            for row in daily_trend
        }
        st.bar_chart(chart_rows, height=220)

    c_dept, c_top = st.columns([1, 1], gap="large")
    with c_dept:
        render_eyebrow(t("admin.dept_title", locale=locale))
        dept_rows = insights.get("by_department") or []
        if not dept_rows:
            st.caption("—")
        else:
            render_bar_list(
                [
                    {
                        "label": format_department(str(d["department"]), locale=locale),
                        "summary": t(
                            "admin.dept_summary",
                            locale=locale,
                            events=format_number_locale(int(d["events"]), locale=locale),
                            users=format_number_locale(int(d["active_users"]), locale=locale),
                            pbi=format_number_locale(int(d["pbi_opens"]), locale=locale),
                            dd=format_number_locale(int(d["dd_handoffs"]), locale=locale),
                        ),
                        "value": int(d["events"]),
                    }
                    for d in dept_rows
                ],
                aria_label=t("admin.dept_title", locale=locale),
            )

    with c_top:
        render_eyebrow(t("admin.top_assets_title", locale=locale))
        top_assets = insights.get("top_assets") or []
        if not top_assets:
            st.caption("—")
            return
        headers = [
            t("admin.col_asset", locale=locale),
            t("admin.col_domain", locale=locale),
            t("admin.col_opens", locale=locale),
            t("admin.col_users", locale=locale),
        ]
        rows = []
        for item in top_assets:
            atype = str(item.get("asset_type") or "dashboard")
            aname = str(item.get("asset_name") or item.get("asset_id") or "")
            display_name = format_table_title(aname) if atype == "table" else aname
            sub = (
                f"{t('shelf.asset.table', locale=locale)} · {aname}"
                if atype == "table"
                else t(f"shelf.asset.{atype}", locale=locale)
            )
            rows.append(
                [
                    {"text": display_name, "subtext": sub},
                    format_domain(str(item.get("domain") or "—"), locale=locale),
                    format_number_locale(int(item.get("opens") or 0), locale=locale),
                    format_number_locale(int(item.get("unique_users") or 0), locale=locale),
                ]
            )
        render_editorial_table(
            headers,
            rows,
            caption=t("admin.top_assets_caption", locale=locale),
            right_align_cols={2, 3},
        )


def _render_insights(user: AuthenticatedUser, *, locale: str) -> None:
    render_section_header(
        t("admin.analytics_title", locale=locale),
        eyebrow=t("admin.analytics_eyebrow", locale=locale, days=format_number_locale(30, locale=locale)),
        level=2,
    )
    _render_insights_toolbar(user, locale=locale)

    status_info = get_portal_status_metrics()
    render_status_card(
        status_value="healthy",
        service_name="data-portal",
        watermark_iso=status_info.get("last_successful_sync_at"),
        locale=locale,
    )

    insights = get_utilization_insights(days=30)
    _render_insights_kpis(insights["summary"], locale=locale)

    st.button(
        t("admin.view_search_gaps", locale=locale),
        key="admin_view_search_gaps",
        icon=material_icon("search"),
        on_click=st.session_state.update,
        kwargs={"portal_admin_subtab": "search_gaps"},
    )

    _render_insights_breakdowns(insights, locale=locale)

def _render_search_gaps(user: AuthenticatedUser, *, locale: str, refresh: Refresh) -> None:
    title = t("admin.search_gaps_tab", locale=locale)
    render_section_header(title, subtitle=t("admin.search_gaps_scope", locale=locale))
    days = st.selectbox(
        t("admin.search_gaps_period", locale=locale), (30, 7),
        format_func=lambda days: t("admin.search_gaps_days", locale=locale, days=days),
        key="admin_search_gaps_period", width=200,
    )
    gaps = get_utilization_insights(days=days)["zero_result_queries"]
    if not gaps:
        render_notice_strip(t("admin.search_gaps_empty", locale=locale), icon="search")
        return

    render_editorial_table(
        [t(f"admin.search_gaps_{key}", locale=locale) for key in ("query", "failed", "total", "last_seen")],
        [
            [
                {"text": row["query"], "mono": True},
                format_number_locale(int(row["search_count"]), locale=locale),
                format_number_locale(int(row["total_searches"]), locale=locale),
                format_date_locale(str(row["last_seen"]), locale=locale),
            ]
            for row in gaps
        ],
        caption=title, right_align_cols={1, 2},
    )
    if user.is_admin or user.has_role("access_approver"):
        query = st.selectbox(
            t("admin.search_gaps_query", locale=locale), [row["query"] for row in gaps], key="admin_gap_query",
        )
        if st.button(t("admin.add_catalog_entry", locale=locale), key="adm_gap_add", icon=material_icon("plus")):
            st.session_state["portal_catalog_prefill_title"] = query
            st.session_state["portal_pending_catalog_prefill"] = query
            st.session_state["portal_admin_subtab"] = "catalog"
            refresh()


def _render_requests_panel(user: AuthenticatedUser, *, locale: str) -> None:
    st.subheader(t("admin.requests_title", locale=locale), anchor=False)
    requests = list_access_requests()
    all_groups = list_all_known_groups()

    if not requests:
        st.caption("—")
        return

    for req in requests:
        with st.container(border=True):
            status_val = str(req.get("status") or "pending")
            status_lbl = t(f"admin.status_{status_val}", locale=locale)
            variant = "granted" if status_val == "approved" else ("restricted" if status_val == "pending" else "accent")
            c_info, c_badge = st.columns([4, 1], vertical_alignment="center")
            with c_info:
                asset_lbl = t(f"shelf.asset.{req.get('asset_type', 'workspace')}", locale=locale)
                st.markdown(
                    f"**{req.get('asset_name') or req.get('asset_id')}** · "
                    f"{req.get('user_name') or req.get('user_email')} (`{req.get('user_email')}`)"
                )
                st.caption(f"{asset_lbl}: `{req.get('asset_id')}`")
            with c_badge:
                st.html(
                    '<div style="display:flex;justify-content:flex-end;">'
                    + badge_html(status_lbl, variant=variant)
                    + "</div>"
                )
            st.write(req["justification"])
            if status_val == "pending" and user.has_role("access_approver"):
                rc1, rc2, rc3 = st.columns([3, 1, 1], vertical_alignment="center")
                grant_grp = rc1.selectbox(
                    t("admin.optional_group", locale=locale),
                    options=[""] + all_groups,
                    format_func=lambda g: t("admin.optional_group", locale=locale) if not g else format_group_name(g, locale=locale),
                    key=f"req_grp_{req['request_id']}",
                    label_visibility="collapsed",
                )
                if rc2.button(
                    t("admin.approve", locale=locale),
                    key=f"req_ok_{req['request_id']}",
                    type="primary",
                    icon=material_icon("check"),
                    width="stretch",
                ):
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
                if rc3.button(
                    t("admin.reject", locale=locale),
                    key=f"req_no_{req['request_id']}",
                    icon=material_icon("x"),
                    width="stretch",
                ):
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
            elif req.get("resolved_by"):
                st.caption(str(req["resolved_by"]))


def _render_catalog_dashboards_tab(
    user: AuthenticatedUser,
    dashboards: list[dict],
    workspaces: list[dict],
    *,
    locale: str,
) -> None:
    col_list, col_form = st.columns([1.2, 1], gap="large")
    with col_list:
        render_eyebrow(t("admin.dashboards_registered", locale=locale))
        for db in dashboards:
            db_id = db["dashboard_id"]
            with st.container(border=True):
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                with c1:
                    st.markdown(f"**{db['name']}**")
                    ws_label = db.get("workspace_name") or db["workspace_id"]
                    req_grps = format_group_list(db.get("required_groups") or (), locale=locale) or "—"
                    linked = ", ".join(db.get("linked_tables") or ()) or t("admin.no_linked_tables", locale=locale)
                    st.caption(f"{ws_label} · {format_domain(db['domain'], locale=locale)} · {req_grps}")
                    st.caption(f"`{linked}`")
                with c2:
                    if st.button(
                        "",
                        key=f"adm_del_db_{db_id}",
                        help=t("admin.delete_item", locale=locale, name=db["name"]),
                        icon=material_icon("trash"),
                    ):
                        delete_dashboard(db_id)
                        record_admin_audit(
                            correlation_id=str(uuid.uuid4()),
                            actor_email=user.email,
                            actor_role=user.primary_admin_role,
                            action="dashboard_delete",
                            resource=f"dashboard:{db_id}",
                            outcome="success",
                        )
                        st.rerun()

    with col_form:
        pending_prefill = st.session_state.pop("portal_pending_catalog_prefill", None)
        if pending_prefill is not None:
            st.session_state["adm_db_name"] = str(pending_prefill)
        if st.session_state.pop("portal_clear_db_form", False):
            for _k in ("adm_db_name", "adm_db_desc", "adm_db_tbls"):
                st.session_state.pop(_k, None)
        with st.form("admin_add_db_form"):
            render_eyebrow(t("admin.add_dashboard", locale=locale))
            ws_name_by_id = {w["workspace_id"]: w["name"] for w in workspaces}
            ws_ids = [w["workspace_id"] for w in workspaces]
            db_ws = st.selectbox(
                t("admin.db_workspace", locale=locale),
                options=ws_ids,
                format_func=lambda wid: ws_name_by_id.get(wid, wid),
                key="adm_db_ws",
            )
            prefill = str(st.session_state.get("portal_catalog_prefill_title") or "")
            db_name = st.text_input(t("admin.db_name", locale=locale), value=prefill, key="adm_db_name")
            db_domain = st.text_input(t("admin.db_domain", locale=locale), value="Enterprise", key="adm_db_dom")
            db_steward = st.text_input(t("admin.db_steward", locale=locale), value=user.email, key="adm_db_steward")
            db_desc = st.text_area(t("admin.db_desc", locale=locale), key="adm_db_desc", height=80)
            db_url = st.text_input(
                t("admin.db_url", locale=locale),
                value="https://app.powerbi.com/reports/new",
                key="adm_db_url",
            )
            db_groups = st.text_input(t("admin.db_groups", locale=locale), value="SELECT_ALL_USERS", key="adm_db_grps")
            db_tables = st.text_input(t("admin.db_tables", locale=locale), key="adm_db_tbls")
            db_feat = st.checkbox(t("admin.db_featured", locale=locale), value=False, key="adm_db_feat")
            if st.form_submit_button(
                t("admin.publish_dashboard", locale=locale),
                type="primary",
                icon=material_icon("plus"),
            ):
                try:
                    saved_db = upsert_dashboard(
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
                    record_admin_audit(
                        correlation_id=str(uuid.uuid4()),
                        actor_email=user.email,
                        actor_role=user.primary_admin_role,
                        action="dashboard_upsert",
                        resource=f"dashboard:{saved_db['dashboard_id']}",
                        outcome="success",
                    )
                    st.session_state["portal_catalog_prefill_title"] = ""
                    st.session_state["portal_clear_db_form"] = True
                    st.success(t("admin.dashboard_published", locale=locale))
                    st.rerun()
                except Exception as exc:
                    logging.getLogger(__name__).warning("Dashboard save failed: %s", type(exc).__name__)
                    st.error(t("admin.dashboard_save_failed", locale=locale))


def _render_catalog_workspaces_tab(
    user: AuthenticatedUser,
    workspaces: list[dict],
    *,
    locale: str,
) -> None:
    col_ws_list, col_ws_form = st.columns([1.2, 1], gap="large")
    with col_ws_list:
        render_eyebrow(t("admin.workspaces_registered", locale=locale))
        for ws in workspaces:
            ws_id = ws["workspace_id"]
            with st.container(border=True):
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                with c1:
                    st.markdown(f"**{ws['name']}** · {format_domain(ws['domain'], locale=locale)}")
                    req_grps = format_group_list(ws.get("required_groups") or (), locale=locale) or "—"
                    st.caption(f"{ws['steward_email']} · {req_grps}")
                with c2:
                    if st.button(
                        "",
                        key=f"adm_del_ws_{ws_id}",
                        help=t("admin.delete_item", locale=locale, name=ws["name"]),
                        icon=material_icon("trash"),
                    ):
                        delete_workspace(ws_id)
                        record_admin_audit(
                            correlation_id=str(uuid.uuid4()),
                            actor_email=user.email,
                            actor_role=user.primary_admin_role,
                            action="workspace_delete",
                            resource=f"workspace:{ws_id}",
                            outcome="success",
                        )
                        st.rerun()

    with col_ws_form:
        if st.session_state.pop("portal_clear_ws_form", False):
            for _k in ("adm_ws_name", "adm_ws_desc"):
                st.session_state.pop(_k, None)
        with st.form("admin_add_ws_form"):
            render_eyebrow(t("admin.add_workspace", locale=locale))
            ws_name = st.text_input(t("admin.ws_name", locale=locale), key="adm_ws_name")
            ws_domain = st.text_input(t("admin.db_domain", locale=locale), value="Enterprise", key="adm_ws_dom")
            ws_steward = st.text_input(t("admin.db_steward", locale=locale), value=user.email, key="adm_ws_steward")
            ws_desc = st.text_input(t("admin.db_desc", locale=locale), key="adm_ws_desc")
            ws_url = st.text_input(
                t("admin.ws_url", locale=locale),
                value="https://app.powerbi.com/groups/new",
                key="adm_ws_url",
            )
            ws_groups = st.text_input(t("admin.ws_groups", locale=locale), value="SELECT_ALL_USERS", key="adm_ws_grps")
            ws_disc = st.checkbox(t("admin.ws_discoverable", locale=locale), value=True, key="adm_ws_disc")
            if st.form_submit_button(
                t("admin.save_workspace", locale=locale),
                type="primary",
                icon=material_icon("plus"),
            ):
                try:
                    saved_ws = upsert_workspace(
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
                    record_admin_audit(
                        correlation_id=str(uuid.uuid4()),
                        actor_email=user.email,
                        actor_role=user.primary_admin_role,
                        action="workspace_upsert",
                        resource=f"workspace:{saved_ws['workspace_id']}",
                        outcome="success",
                    )
                    st.session_state["portal_clear_ws_form"] = True
                    st.success(t("admin.workspace_saved", locale=locale))
                    st.rerun()
                except Exception as exc:
                    logging.getLogger(__name__).warning("Workspace save failed: %s", type(exc).__name__)
                    st.error(t("admin.workspace_save_failed", locale=locale))


def _render_catalog_notices_tab(
    user: AuthenticatedUser,
    announcements: list[dict],
    *,
    locale: str,
) -> None:
    col_ann_list, col_ann_form = st.columns([1.2, 1], gap="large")
    with col_ann_list:
        render_eyebrow(t("admin.notices_title", locale=locale))
        for ann in announcements:
            cat_lbl = t(f"admin.cat_{ann['category']}", locale=locale)
            render_notice_strip(
                ann["body"],
                title=ann["title"],
                badge=cat_lbl,
                badge_variant="accent",
                icon="activity",
                meta=t("admin.target_prefix", locale=locale, groups=", ".join(ann.get("target_groups") or ())),
            )
            if st.button(
                t("admin.delete_item", locale=locale, name=ann["title"]),
                key=f"del_ann_{ann['announcement_id']}",
                icon=material_icon("trash"),
            ):
                delete_announcement(ann["announcement_id"])
                record_admin_audit(
                    correlation_id=str(uuid.uuid4()),
                    actor_email=user.email,
                    actor_role=user.primary_admin_role,
                    action="announcement_delete",
                    resource=f"announcement:{ann['announcement_id']}",
                    outcome="success",
                )
                st.rerun()

    with col_ann_form:
        if st.session_state.pop("portal_clear_notice_form", False):
            for _k in ("adm_notice_title", "adm_notice_body"):
                st.session_state.pop(_k, None)
        with st.form("admin_notice_form"):
            render_eyebrow(t("admin.post_notice", locale=locale))
            n_title = st.text_input(t("admin.notice_title", locale=locale), key="adm_notice_title")
            n_cat = st.selectbox(
                t("admin.notice_category", locale=locale),
                options=["notice", "release", "maintenance"],
                format_func=lambda c: t(f"admin.cat_{c}", locale=locale),
                key="adm_notice_cat",
            )
            n_body = st.text_area(t("admin.notice_body", locale=locale), key="adm_notice_body")
            n_groups = st.text_input(t("admin.notice_groups", locale=locale), value="SELECT_ALL_USERS", key="adm_notice_grps")
            if st.form_submit_button(
                t("admin.publish_notice", locale=locale),
                type="primary",
                icon=material_icon("plus"),
            ):
                if n_title.strip() and n_body.strip():
                    created_ann = create_announcement(
                        n_title.strip(),
                        n_body.strip(),
                        n_cat,
                        [g.strip() for g in n_groups.split(",") if g.strip()] or ["SELECT_ALL_USERS"],
                        user.email,
                    )
                    record_admin_audit(
                        correlation_id=str(uuid.uuid4()),
                        actor_email=user.email,
                        actor_role=user.primary_admin_role,
                        action="announcement_create",
                        resource=f"announcement:{created_ann['announcement_id']}",
                        outcome="success",
                    )
                    st.session_state["portal_clear_notice_form"] = True
                    st.success(t("admin.notice_published", locale=locale))
                    st.rerun()


def _render_catalog_and_requests(user: AuthenticatedUser, *, locale: str) -> None:
    if not user.is_admin:
        _render_requests_panel(user, locale=locale)
        return

    all_groups = list_all_known_groups()
    workspaces = list_authorized_workspaces(all_groups, include_discoverable=True)
    dashboards = list_authorized_dashboards(all_groups, include_discoverable=True)
    requests = list_access_requests()
    announcements = list_announcements_for_groups(all_groups)
    pending_count = sum(1 for r in requests if r.get("status") == "pending")

    if user.has_role("service_operator") and st.button(
        t("admin.run_pbi_sync", locale=locale),
        key="adm_catalog_pbi_sync",
        icon=material_icon("sync"),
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

    tab_dashboards, tab_workspaces, tab_requests, tab_notices = st.tabs(
        [
            t("admin.tab_dashboards", locale=locale, count=format_number_locale(len(dashboards), locale=locale)),
            t("admin.tab_workspaces", locale=locale, count=format_number_locale(len(workspaces), locale=locale)),
            t("admin.tab_requests", locale=locale, count=format_number_locale(pending_count, locale=locale)),
            t("admin.tab_notices", locale=locale, count=format_number_locale(len(announcements), locale=locale)),
        ]
    )

    with tab_dashboards:
        _render_catalog_dashboards_tab(user, dashboards, workspaces, locale=locale)
    with tab_workspaces:
        _render_catalog_workspaces_tab(user, workspaces, locale=locale)
    with tab_requests:
        _render_requests_panel(user, locale=locale)
    with tab_notices:
        _render_catalog_notices_tab(user, announcements, locale=locale)


def render_admin(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Stewardship Admin area strictly gated on admin/scoped roles."""
    render_guarded_fragment(_render_admin, user, locale=locale)


def _render_admin(user: AuthenticatedUser, locale: str, refresh: Refresh) -> None:
    if not user.has_role("operations_viewer", "service_operator", "access_approver"):
        st.error(t("errors.http_403", locale=locale))
        return

    render_section_header(
        t("nav.admin", locale=locale),
        eyebrow=t("admin.eyebrow", locale=locale),
        level=1,
    )

    available_subtabs: list[tuple[str, str, str]] = []
    if user.is_admin or user.has_role("operations_viewer", "service_operator"):
        available_subtabs.append(("insights", t("admin.insights_tab", locale=locale), "barChart"))
        available_subtabs.append(("search_gaps", t("admin.search_gaps_tab", locale=locale), "search"))
    if user.is_admin or user.has_role("access_approver"):
        available_subtabs.append(("catalog", t("admin.catalog_tab", locale=locale), "edit"))

    cur_sub = st.session_state.get("portal_admin_subtab", "insights")
    valid_ids = [sid for sid, _, _ in available_subtabs]
    if cur_sub not in valid_ids:
        cur_sub = valid_ids[0]

    with st.container(key="portal_stewardship_nav", horizontal=True, gap="small"):
        for sid, slabel, sicon in available_subtabs:
            st.button(
                slabel,
                key=f"admin_subtab_{sid}",
                type="primary" if cur_sub == sid else "secondary",
                icon=material_icon(sicon),
                on_click=st.session_state.update,
                kwargs={"portal_admin_subtab": sid},
            )

    st.divider()
    if cur_sub == "insights":
        _render_insights(user, locale=locale)
    elif cur_sub == "catalog":
        _render_catalog_and_requests(user, locale=locale)
    elif cur_sub == "search_gaps":
        _render_search_gaps(user, locale=locale, refresh=refresh)

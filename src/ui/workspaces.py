"""Dashboards & Workspaces catalog view with discoverable toggle, table inspection, and Access Request."""
from __future__ import annotations

import logging

import streamlit as st

from src.auth import AuthenticatedUser
from src.db import (
    create_access_request,
    delete_preference,
    get_user_preferences,
    list_access_requests,
    list_authorized_dashboards,
    list_authorized_workspaces,
    upsert_preference,
)
from src.services.dd_client import get_table_detail
from src.platform_auth import dictionary_access_token
from src.ui.i18n import format_domain, t
from src.ui.state import log_ui_event, run_async


def _render_table_detail_panel(user: AuthenticatedUser, table_name: str, *, locale: str) -> None:
    detail = run_async(
        get_table_detail(
            table_name,
            user.effective_groups,
            bearer_token=run_async(dictionary_access_token(user)),
            is_simulating=user.is_simulating,
        )
    )
    with st.container(key="portal_table_detail", border=True):
        st.caption(t("dialog.table_eyebrow", locale=locale))
        if not detail:
            st.warning(t("dialog.table_not_accessible", locale=locale))
        else:
            st.subheader(detail["full_name"])
            st.caption(
                t(
                    "dialog.table_meta",
                    locale=locale,
                    domain=format_domain(detail.get("domain") or "—", locale=locale),
                    steward=detail.get("steward_email") or "—",
                    quality=f"{detail.get('dq_score') or '—'} ({detail.get('dq_status') or '—'})",
                )
            )
            st.write(detail.get("description") or t("dialog.table_no_desc", locale=locale))
            if detail.get("columns"):
                st.dataframe(detail["columns"], width="stretch", hide_index=True)
            st.link_button(t("dialog.open_dictionary", locale=locale), detail["dd_app_link"])
        if st.button(t("a11y.close_table_preview", locale=locale), key="ws_close_table_detail"):
            st.session_state["portal_selected_table"] = None
            st.rerun()


def _render_access_request_form(user: AuthenticatedUser, target: dict[str, str], *, locale: str) -> None:
    with st.container(border=True):
        st.caption(t("dialog.access_eyebrow", locale=locale))
        st.subheader(target["name"])
        with st.form(key="portal_access_request_form"):
            justification = st.text_area(
                t("dialog.access_justification_label", locale=locale),
                placeholder=t("dialog.access_placeholder", locale=locale),
                key="portal_access_justification",
            )
            c1, c2 = st.columns(2)
            submitted = c1.form_submit_button(t("dialog.submit_access", locale=locale), type="primary")
            cancelled = c2.form_submit_button(t("dialog.cancel", locale=locale))
            if cancelled:
                st.session_state["portal_access_target"] = None
                st.rerun()
            if submitted:
                if len(justification.strip()) < 4:
                    st.error(t("dialog.access_failed", locale=locale))
                else:
                    try:
                        create_access_request(
                            user_oid=user.oid,
                            user_email=user.email,
                            user_name=user.name,
                            asset_type=target["asset_type"],
                            asset_id=target["asset_id"],
                            justification=justification.strip(),
                            effective_groups=user.effective_groups,
                        )
                        log_ui_event(
                            user,
                            "access_request",
                            asset_type=target["asset_type"],
                            asset_id=target["asset_id"],
                        )
                        st.session_state["portal_status_banner"] = t(
                            "dialog.access_submitted", locale=locale, name=target["name"]
                        )
                        st.session_state["portal_access_target"] = None
                        st.rerun()
                    except ValueError as exc:
                        logging.getLogger(__name__).warning("Access request failed: %s", type(exc).__name__)
                        st.error(t("dialog.access_failed", locale=locale))


def render_workspaces(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Dashboards & Workspaces with discoverable toggle and access requests."""
    st.title(t("workspaces.title", locale=locale), anchor=False)

    if st.session_state.get("portal_status_banner"):
        st.success(st.session_state["portal_status_banner"])
        st.session_state["portal_status_banner"] = None

    include_disc = st.toggle(
        t("workspaces.show_discoverable", locale=locale),
        value=bool(st.session_state.get("portal_include_discoverable", False)),
        key="ws_include_discoverable_toggle",
    )
    st.session_state["portal_include_discoverable"] = include_disc

    groups = user.effective_groups
    pins, _ = get_user_preferences(user.oid)
    pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
    pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}

    workspaces = list_authorized_workspaces(groups, include_discoverable=include_disc, pinned_ids=pinned_ws)
    ws_filter = st.session_state.get("portal_workspace_filter")
    dashboards = list_authorized_dashboards(
        groups,
        include_discoverable=include_disc,
        workspace_id=ws_filter,
        pinned_ids=pinned_db,
    )

    domains = sorted({w["domain"] for w in workspaces} | {d["domain"] for d in dashboards})
    domain_options = ["all"] + domains
    cur_dom = st.session_state.get("portal_domain_filter", "all")
    if cur_dom not in domain_options:
        cur_dom = "all"
    selected_dom = st.selectbox(
        t("a11y.filter_by_domain", locale=locale),
        options=domain_options,
        index=domain_options.index(cur_dom),
        format_func=lambda d: t("workspaces.all_domains", locale=locale) if d == "all" else format_domain(d, locale=locale),
        key="ws_domain_select",
    )
    st.session_state["portal_domain_filter"] = selected_dom

    if selected_dom != "all":
        workspaces = [w for w in workspaces if w["domain"] == selected_dom]
        dashboards = [d for d in dashboards if d["domain"] == selected_dom]

    if st.session_state.get("portal_selected_table"):
        _render_table_detail_panel(user, st.session_state["portal_selected_table"], locale=locale)

    if st.session_state.get("portal_access_target"):
        _render_access_request_form(user, st.session_state["portal_access_target"], locale=locale)

    st.subheader(t("workspaces.workspaces_heading", locale=locale, count=len(workspaces)))
    for ws in workspaces:
        with st.container(key=f"portal_record_workspace_{ws['workspace_id']}"):
            badge = t("workspaces.granted", locale=locale) if ws["has_access"] else t("workspaces.restricted", locale=locale)
            st.caption(f"{format_domain(ws['domain'], locale=locale)} · {badge}")
            st.subheader(ws["name"], anchor=False)
            st.write(ws["description"])
            st.caption(t("workspaces.owner_dashboards_many", locale=locale, owner=ws["steward_email"], count=ws["dashboard_count"]))
            c1, c2, c3 = st.columns(3)
            with c1:
                if ws["has_access"] and ws.get("workspace_url"):
                    st.link_button(t("workspaces.open_workspace", locale=locale), ws["workspace_url"])
                else:
                    if st.button(t("workspaces.request_access", locale=locale), key=f"ws_req_{ws['workspace_id']}"):
                        st.session_state["portal_access_target"] = {
                            "asset_type": "workspace",
                            "asset_id": ws["workspace_id"],
                            "name": ws["name"],
                        }
                        st.rerun()
            with c2:
                if st.button(t("workspaces.filter_reports", locale=locale), key=f"ws_filt_{ws['workspace_id']}"):
                    st.session_state["portal_workspace_filter"] = ws["workspace_id"]
                    st.rerun()
            with c3:
                lbl = t("workspaces.pinned", locale=locale) if ws["is_pinned"] else t("workspaces.pin", locale=locale)
                if st.button(lbl, key=f"ws_pin_{ws['workspace_id']}"):
                    if ws["is_pinned"]:
                        delete_preference(user.oid, "workspace", ws["workspace_id"], "pin")
                    else:
                        upsert_preference(user.oid, "workspace", ws["workspace_id"], "pin")
                    st.rerun()

    if ws_filter:
        if st.button(t("workspaces.clear_workspace_filter", locale=locale), key="ws_clear_filter"):
            st.session_state["portal_workspace_filter"] = None
            st.rerun()

    st.subheader(t("workspaces.dashboards_heading", locale=locale, count=len(dashboards)))
    for db in dashboards:
        with st.container(key=f"portal_record_dashboard_{db['dashboard_id']}"):
            badge = t("workspaces.granted", locale=locale) if db["has_access"] else t("workspaces.restricted", locale=locale)
            st.caption(f"{format_domain(db['domain'], locale=locale)} · {badge}")
            st.subheader(db["name"], anchor=False)
            st.write(db["description"])
            st.caption(
                t(
                    "workspaces.refreshes",
                    locale=locale,
                    workspace=db.get("workspace_name") or db["workspace_id"],
                    cadence=db["refresh_cadence"],
                )
            )
            b1, b2, b3 = st.columns(3)
            with b1:
                if db["has_access"] and db.get("embed_or_deep_url"):
                    st.link_button(t("workspaces.open_pbi", locale=locale), db["embed_or_deep_url"])
                else:
                    if st.button(t("workspaces.request_access", locale=locale), key=f"db_req_{db['dashboard_id']}"):
                        st.session_state["portal_access_target"] = {
                            "asset_type": "dashboard",
                            "asset_id": db["dashboard_id"],
                            "name": db["name"],
                        }
                        st.rerun()
            with b2:
                if db.get("linked_tables"):
                    first_tbl = db["linked_tables"][0]
                    if st.button(t("workspaces.inspect_lineage", locale=locale), key=f"db_tbl_{db['dashboard_id']}"):
                        st.session_state["portal_selected_table"] = first_tbl
                        log_ui_event(user, "dictionary_handoff", asset_type="table", asset_id=first_tbl)
                        st.rerun()
            with b3:
                lbl = t("workspaces.pinned", locale=locale) if db["is_pinned"] else t("workspaces.pin", locale=locale)
                if st.button(lbl, key=f"db_pin_{db['dashboard_id']}"):
                    if db["is_pinned"]:
                        delete_preference(user.oid, "dashboard", db["dashboard_id"], "pin")
                    else:
                        upsert_preference(user.oid, "dashboard", db["dashboard_id"], "pin")
                    st.rerun()

    my_reqs = list_access_requests(user_oid=user.oid)
    if my_reqs:
        with st.expander(t("admin.requests_tab", locale=locale), expanded=False):
            st.dataframe(my_reqs, width="stretch", hide_index=True)

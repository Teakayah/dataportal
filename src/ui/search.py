"""Unified Search view across Power BI workspaces/dashboards and Data Dictionary tables."""
from __future__ import annotations

import streamlit as st

from src.auth import AuthenticatedUser
from src.db import get_user_preferences, list_authorized_dashboards, list_authorized_workspaces
from src.services.dd_client import search_tables
from src.platform_auth import dictionary_access_token
from src.services.demo_handoff import dictionary_table_link
from src.ui.i18n import format_domain, t
from src.ui.state import log_ui_event, run_async


def render_search(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Unified Search across Power BI + Data Dictionary."""
    st.title(t("nav.search", locale=locale), anchor=False)

    with st.container(key="portal_search_filters"):
        c1, c2 = st.columns([4, 2], vertical_alignment="bottom")
        with c1:
            query = st.text_input(
                t("a11y.unified_search_label", locale=locale),
                value=str(st.session_state.get("portal_search_query", "")),
                placeholder=t("search.placeholder", locale=locale),
                key="search_query_input",
                label_visibility="collapsed",
            )
            st.session_state["portal_search_query"] = query
        with c2:
            scope = st.selectbox(
                t("a11y.search_scope", locale=locale),
                options=["all", "pbi", "tables"],
                index=["all", "pbi", "tables"].index(st.session_state.get("portal_search_scope", "all")),
                format_func=lambda s: {
                    "all": t("search.all", locale=locale),
                    "pbi": t("search.pbi_only", locale=locale),
                    "tables": t("search.tables_only", locale=locale),
                }[s],
                key="search_scope_select",
                label_visibility="collapsed",
            )
            st.session_state["portal_search_scope"] = scope

        include_disc = st.toggle(
            t("workspaces.show_discoverable", locale=locale),
            value=bool(st.session_state.get("portal_include_discoverable", False)),
            key="search_include_disc",
        )
        st.session_state["portal_include_discoverable"] = include_disc

    stripped = query.strip()
    if not stripped:
        st.info(t("search.initial_prompt", locale=locale))
        return

    groups = user.effective_groups
    pins, _ = get_user_preferences(user.oid)
    pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
    pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}
    pinned_tbl = {p["asset_id"] for p in pins if p["asset_type"] == "table"}

    needle = stripped.lower()
    all_ws = list_authorized_workspaces(groups, include_discoverable=include_disc, pinned_ids=pinned_ws)
    all_db = list_authorized_dashboards(groups, include_discoverable=include_disc, pinned_ids=pinned_db)
    matched_ws = [
        w
        for w in all_ws
        if needle in w["name"].lower() or needle in w["description"].lower() or needle in w["domain"].lower()
    ]
    matched_db = [
        d
        for d in all_db
        if needle in d["name"].lower()
        or needle in d["description"].lower()
        or needle in d["domain"].lower()
        or any(needle in tag.lower() for tag in d.get("tags", []))
        or any(needle in tbl.lower() for tbl in d.get("linked_tables", []))
    ]
    matched_tbl = run_async(
        search_tables(
            stripped,
            groups,
            bearer_token=run_async(dictionary_access_token(user)),
            is_simulating=user.is_simulating,
            pinned_ids=pinned_tbl,
        )
    )

    if scope == "pbi":
        matched_tbl = []
    elif scope == "tables":
        matched_ws = []
        matched_db = []

    total = len(matched_ws) + len(matched_db) + len(matched_tbl)
    log_ui_event(user, "search", query_text=stripped, results_count=total)

    if total == 0:
        st.warning(t("search.empty_title", locale=locale))
        st.write(t("search.empty_body", locale=locale))
        return

    msg_key = "search.results_live_one" if total == 1 else "search.results_live_many"
    st.caption(t(msg_key, locale=locale, count=total, query=stripped))

    if matched_db:
        st.subheader(t("search.dashboards_heading", locale=locale, count=len(matched_db)))
        for db in matched_db:
            with st.container(key=f"portal_record_dashboard_{db['dashboard_id']}"):
                st.caption(format_domain(db["domain"], locale=locale))
                st.subheader(db["name"], anchor=False)
                st.write(db["description"])
                if db["has_access"] and db.get("embed_or_deep_url"):
                    st.link_button(t("workspaces.open_pbi", locale=locale), db["embed_or_deep_url"])

    if matched_ws:
        st.subheader(t("search.workspaces_heading", locale=locale, count=len(matched_ws)))
        for ws in matched_ws:
            with st.container(key=f"portal_record_workspace_{ws['workspace_id']}"):
                st.caption(format_domain(ws["domain"], locale=locale))
                st.subheader(ws["name"], anchor=False)
                st.write(ws["description"])

    if matched_tbl:
        st.subheader(t("search.datasets_heading", locale=locale, count=len(matched_tbl)))
        for tbl in matched_tbl:
            with st.container(key=f"portal_record_table_{tbl['full_name']}"):
                domain = format_domain(tbl.get("domain") or "—", locale=locale)
                st.caption(f'{domain} · {t("search.col_quality", locale=locale)} {tbl.get("dq_score") or "—"}')
                st.code(tbl["full_name"], language=None)
                st.write(tbl.get("table_description") or "")
                with st.container(horizontal=True):
                    st.link_button(
                        t("overview.open_dictionary", locale=locale),
                        dictionary_table_link(tbl["full_name"], is_simulating=user.is_simulating),
                    )
                    if st.button(t("search.definition_btn", locale=locale), key=f"srch_def_{tbl['full_name']}"):
                        st.session_state["portal_selected_table"] = tbl["full_name"]
                        st.session_state["portal_tab"] = "workspaces"
                        st.rerun()

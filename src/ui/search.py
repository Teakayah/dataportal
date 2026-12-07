"""Unified Search view across Power BI workspaces/dashboards and Data Dictionary tables."""
from __future__ import annotations

import streamlit as st
from platform_ui.components import render_editorial_card_body, render_eyebrow, render_section_header
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.db import (
    delete_preference,
    get_user_preferences,
    list_authorized_dashboards,
    list_authorized_workspaces,
    upsert_preference,
)
from src.platform_auth import dictionary_access_token
from src.services.dd_client import search_tables
from src.services.demo_handoff import dictionary_table_link
from src.ui.i18n import format_domain, format_number_locale, format_table_title, t
from src.ui.state import (
    log_ui_event,
    push_toast,
    run_async,
    sync_tab_to_query_params,
    tracked_asset_url,
)

_SAMPLE_TOPICS = (
    ("grant", "topic_grants"),
    ("encumbrance", "topic_encumbrances"),
    ("compensation", "topic_compensation"),
    ("cloud", "topic_cloud"),
)


def _toggle_pin(
    user: AuthenticatedUser,
    asset_type: str,
    asset_id: str,
    is_pinned: bool,
    *,
    locale: str,
) -> None:
    if is_pinned:
        delete_preference(user.oid, asset_type, asset_id, "pin")
        push_toast(t("shelf.toast_removed", locale=locale), icon=material_icon("pin"))
    else:
        upsert_preference(user.oid, asset_type, asset_id, "pin")
        push_toast(t("shelf.toast_pinned", locale=locale), icon=material_icon("pin"))


def _apply_sample_query(term: str) -> None:
    st.session_state["portal_pending_search_query"] = term
    st.session_state["portal_search_query"] = term
    st.session_state["portal_last_logged_search"] = None


def render_search(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Unified Search across Power BI + Data Dictionary without rerun telemetry spam."""
    render_section_header(
        t("nav.search", locale=locale),
        eyebrow=t("search.eyebrow", locale=locale),
        level=1,
    )

    include_disc = st.toggle(
        t("workspaces.show_discoverable", locale=locale),
        value=bool(st.session_state.get("portal_include_discoverable", False)),
        key="search_include_disc",
    )
    st.session_state["portal_include_discoverable"] = include_disc

    pending_search = st.session_state.pop("portal_pending_search_query", None)
    if pending_search is not None:
        st.session_state["search_query_input"] = str(pending_search)
        st.session_state["portal_search_query"] = str(pending_search)
        st.session_state["portal_last_logged_search"] = None
    elif "search_query_input" not in st.session_state:
        st.session_state["search_query_input"] = str(st.session_state.get("portal_search_query", ""))

    with st.container(key="portal_search_filters"):
        c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
        with c1:
            query = st.text_input(
                t("a11y.unified_search_label", locale=locale),
                placeholder=t("search.placeholder", locale=locale),
                key="search_query_input",
                label_visibility="collapsed",
            )
            st.session_state["portal_search_query"] = query
        with c2:
            if st.button(
                t("search.submit", locale=locale),
                key="search_submit_btn",
                type="primary",
                icon=material_icon("search"),
                width="stretch",
            ):
                st.session_state["portal_last_logged_search"] = None

        cur_scope = str(st.session_state.get("portal_search_scope", "all"))
        if cur_scope not in ("all", "pbi", "tables"):
            cur_scope = "all"
            st.session_state["portal_search_scope"] = "all"

        with st.container(key="portal_scope_pills", horizontal=True, vertical_alignment="center", gap="small"):
            for scope_id, scope_key in (("all", "search.all"), ("pbi", "search.pbi_only"), ("tables", "search.tables_only")):
                if st.button(
                    t(scope_key, locale=locale),
                    key=f"search_scope_pill_{scope_id}",
                    type="primary" if cur_scope == scope_id else "secondary",
                ):
                    st.session_state["portal_search_scope"] = scope_id
                    st.rerun()

            st.caption(t("search.try_label", locale=locale), width="content")
            for term, topic_key in _SAMPLE_TOPICS:
                st.button(
                    t(f"search.{topic_key}", locale=locale),
                    key=f"search_sample_{term}",
                    icon=material_icon("tag"),
                    on_click=_apply_sample_query,
                    args=(term,),
                )
            st.html('<span class="platform-kbd-hint" aria-hidden="true">⌘K</span>', width="content")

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
    matched_tbl = []
    if cur_scope != "pbi":
        matched_tbl = run_async(
            search_tables(
                stripped,
                groups,
                bearer_token=run_async(dictionary_access_token(user)),
                is_simulating=user.is_simulating,
                pinned_ids=pinned_tbl,
                report_unavailable=True,
            )
        )

    if cur_scope == "tables":
        matched_ws = []
        matched_db = []

    dictionary_unavailable = matched_tbl is None
    if dictionary_unavailable:
        st.warning(t("app.dictionary_unavailable", locale=locale))
        matched_tbl = []

    total = len(matched_ws) + len(matched_db) + len(matched_tbl)
    search_sig = (needle, cur_scope, include_disc)
    if not dictionary_unavailable and st.session_state.get("portal_last_logged_search") != search_sig:
        log_ui_event(user, "search", query_text=stripped, results_count=total)
        st.session_state["portal_last_logged_search"] = search_sig

    if total == 0:
        if dictionary_unavailable:
            return
        with st.container(border=True):
            st.subheader(t("search.empty_title", locale=locale), anchor=False)
            st.write(t("search.empty_body", locale=locale))
            if st.button(
                t("overview.open_assistant", locale=locale),
                key="search_empty_assistant",
                type="primary",
                icon=material_icon("compass"),
            ):
                st.session_state["portal_assistant_question"] = stripped
                st.session_state["portal_pending_assistant_question"] = stripped
                st.session_state["portal_tab"] = "assistant"
                sync_tab_to_query_params("assistant")
                st.rerun()
        return

    msg_key = "search.results_live_one" if total == 1 else "search.results_live_many"
    st.caption(t(msg_key, locale=locale, count=format_number_locale(total, locale=locale), query=stripped))

    if matched_db:
        render_eyebrow(t("search.dashboards_heading", locale=locale, count=format_number_locale(len(matched_db), locale=locale)))
        for i in range(0, len(matched_db), 2):
            cols = st.columns(2, gap="medium")
            for col, db in zip(cols, matched_db[i : i + 2]):
                db_id = db["dashboard_id"]
                with col, st.container(key=f"portal_card_srch_db_{db_id}"):
                    render_editorial_card_body(
                        eyebrow=format_domain(db["domain"], locale=locale),
                        title=db["name"],
                        badge=(
                            t("workspaces.granted" if db["has_access"] else "workspaces.restricted", locale=locale),
                            "granted" if db["has_access"] else "restricted",
                            "check" if db["has_access"] else "lock",
                        ),
                    )
                    st.write(db["description"])
                    with st.container(horizontal=True, gap="small"):
                        tracked_db = tracked_asset_url(
                            "dashboard",
                            db_id,
                            db.get("embed_or_deep_url"),
                            is_simulating=user.is_simulating,
                        )
                        if db["has_access"] and tracked_db:
                            st.link_button(
                                t("workspaces.open_pbi", locale=locale),
                                tracked_db,
                                type="primary",
                                icon=material_icon("external"),
                            )
                        else:
                            if st.button(
                                t("workspaces.request_access", locale=locale),
                                key=f"srch_db_req_{db_id}",
                                type="primary",
                                icon=material_icon("lock"),
                            ):
                                st.session_state["portal_selected_table"] = None
                                st.session_state["portal_access_target"] = {
                                    "asset_type": "dashboard",
                                    "asset_id": db_id,
                                    "name": db["name"],
                                }
                                st.rerun()
                        is_pinned = bool(db.get("is_pinned"))
                        if st.button(
                            t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                            key=f"srch_db_pin_{db_id}",
                            icon=material_icon("pin"),
                        ):
                            _toggle_pin(user, "dashboard", db_id, is_pinned, locale=locale)
                            st.rerun()

    if matched_ws:
        render_eyebrow(t("search.workspaces_heading", locale=locale, count=format_number_locale(len(matched_ws), locale=locale)))
        for i in range(0, len(matched_ws), 2):
            cols = st.columns(2, gap="medium")
            for col, ws in zip(cols, matched_ws[i : i + 2]):
                ws_id = ws["workspace_id"]
                with col, st.container(key=f"portal_card_srch_ws_{ws_id}"):
                    render_editorial_card_body(
                        eyebrow=format_domain(ws["domain"], locale=locale),
                        title=ws["name"],
                        badge=(
                            t("workspaces.granted" if ws["has_access"] else "workspaces.restricted", locale=locale),
                            "granted" if ws["has_access"] else "restricted",
                            "check" if ws["has_access"] else "lock",
                        ),
                    )
                    st.write(ws["description"])
                    with st.container(horizontal=True, gap="small"):
                        tracked_ws = tracked_asset_url(
                            "workspace",
                            ws_id,
                            ws.get("workspace_url"),
                            is_simulating=user.is_simulating,
                        )
                        if ws["has_access"] and tracked_ws:
                            st.link_button(
                                t("workspaces.open_workspace", locale=locale),
                                tracked_ws,
                                type="primary",
                                icon=material_icon("external"),
                            )
                        else:
                            if st.button(
                                t("workspaces.request_access", locale=locale),
                                key=f"srch_ws_req_{ws_id}",
                                type="primary",
                                icon=material_icon("lock"),
                            ):
                                st.session_state["portal_selected_table"] = None
                                st.session_state["portal_access_target"] = {
                                    "asset_type": "workspace",
                                    "asset_id": ws_id,
                                    "name": ws["name"],
                                }
                                st.rerun()
                        is_pinned = bool(ws.get("is_pinned"))
                        if st.button(
                            t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                            key=f"srch_ws_pin_{ws_id}",
                            icon=material_icon("pin"),
                        ):
                            _toggle_pin(user, "workspace", ws_id, is_pinned, locale=locale)
                            st.rerun()

    if matched_tbl:
        render_eyebrow(t("search.datasets_heading", locale=locale, count=format_number_locale(len(matched_tbl), locale=locale)))
        for tbl in matched_tbl:
            full_name = tbl["full_name"]
            with st.container(key=f"portal_record_table_{full_name}"):
                domain = format_domain(tbl.get("domain") or tbl.get("schema_name") or "—", locale=locale)
                dq_score = tbl.get("dq_score")
                dq_status = tbl.get("dq_status")
                dq_text = f"{dq_score} ({dq_status})" if dq_score and dq_status else str(dq_score or dq_status or "—")

                render_editorial_card_body(
                    eyebrow=domain,
                    title=format_table_title(full_name),
                    badge=(
                        f"{t('search.col_quality', locale=locale)}: {dq_text}",
                        "granted",
                        "check",
                    ),
                    meta_lines=[full_name],
                )
                st.write(tbl.get("table_description") or "—")
                with st.container(horizontal=True, gap="small"):
                    if st.button(
                        t("search.definition_btn", locale=locale),
                        key=f"srch_def_{full_name}",
                        type="primary",
                        icon=material_icon("book"),
                    ):
                        st.session_state["portal_access_target"] = None
                        st.session_state["portal_selected_table"] = full_name
                        st.session_state["portal_last_logged_table"] = None
                        st.rerun()
                    tracked_tbl = tracked_asset_url(
                        "table",
                        full_name,
                        dictionary_table_link(full_name, is_simulating=user.is_simulating),
                        is_simulating=user.is_simulating,
                    )
                    if tracked_tbl:
                        st.link_button(
                            t("overview.open_dictionary", locale=locale),
                            tracked_tbl,
                            icon=material_icon("external"),
                        )
                    is_pinned = bool(tbl.get("is_pinned"))
                    if st.button(
                        t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                        key=f"srch_tbl_pin_{full_name}",
                        icon=material_icon("pin"),
                    ):
                        _toggle_pin(user, "table", full_name, is_pinned, locale=locale)
                        st.rerun()

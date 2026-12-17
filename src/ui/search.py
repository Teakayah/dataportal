"""Unified Search view across Power BI workspaces/dashboards and Data Dictionary tables."""
from __future__ import annotations

from platform_core.performance import Operation, measure
import streamlit as st
from platform_ui.components import render_editorial_card_body, render_eyebrow, render_section_header
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.db import (
    delete_preference,
    get_user_preferences,
    list_authorized_dashboards,
    list_authorized_workspaces,
    read_search_catalog,
    upsert_preference,
)
from src.platform_auth import dictionary_access_token
from src.services.dd_client import search_table_page
from src.services.demo_handoff import dictionary_table_link
from src.ui.cards import open_access_request, open_table_preview
from src.ui.fragments import Refresh, render_guarded_fragment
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
_DATASET_PAGE_SIZE = 25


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


def _render_search_filters(*, locale: str) -> tuple[str, str, bool]:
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
                st.button(
                    t(scope_key, locale=locale),
                    key=f"search_scope_pill_{scope_id}",
                    type="primary" if cur_scope == scope_id else "secondary",
                    on_click=st.session_state.update,
                    args=({"portal_search_scope": scope_id},),
                )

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

    return query, cur_scope, include_disc


def _open_assistant_for_search(query: str) -> None:
    st.session_state["portal_assistant_question"] = query
    st.session_state["portal_pending_assistant_question"] = query
    st.session_state["portal_tab"] = "assistant"
    sync_tab_to_query_params("assistant")


def _render_empty_search(stripped: str, *, locale: str) -> None:
    with st.container(border=True):
        st.subheader(t("search.empty_title", locale=locale), anchor=False)
        st.write(t("search.empty_body", locale=locale))
        st.button(
            t("overview.open_assistant", locale=locale),
            key="search_empty_assistant",
            type="primary",
            icon=material_icon("compass"),
            on_click=_open_assistant_for_search,
            args=(stripped,),
        )


def _render_pbi_hit_grid(
    user: AuthenticatedUser,
    items: list[dict],
    *,
    heading_key: str,
    asset_type: str,
    card_prefix: str,
    id_key: str,
    url_key: str,
    open_key: str,
    pin_prefix: str,
    locale: str,
) -> None:
    if not items:
        return
    render_eyebrow(t(heading_key, locale=locale, count=format_number_locale(len(items), locale=locale)))
    for i in range(0, len(items), 2):
        cols = st.columns(2, gap="medium")
        for col, item in zip(cols, items[i : i + 2]):
            item_id = item[id_key]
            with col, st.container(key=f"{card_prefix}{item_id}"):
                render_editorial_card_body(
                    eyebrow=format_domain(item["domain"], locale=locale),
                    title=item["name"],
                    badge=(
                        t("workspaces.granted" if item["has_access"] else "workspaces.restricted", locale=locale),
                        "granted" if item["has_access"] else "restricted",
                        "check" if item["has_access"] else "lock",
                    ),
                )
                st.write(item["description"])
                with st.container(horizontal=True, gap="small"):
                    tracked_url = tracked_asset_url(
                        asset_type,
                        item_id,
                        item.get(url_key),
                        is_simulating=user.is_simulating,
                    )
                    if item["has_access"] and tracked_url:
                        st.link_button(
                            t(open_key, locale=locale),
                            tracked_url,
                            type="primary",
                            icon=material_icon("external"),
                        )
                    elif st.button(
                        t("workspaces.request_access", locale=locale),
                        key=f"{pin_prefix}_req_{item_id}",
                        type="primary",
                        icon=material_icon("lock"),
                    ):
                        open_access_request(asset_type, item_id, item["name"])

                    is_pinned = bool(item.get("is_pinned"))
                    if st.button(
                        t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                        key=f"{pin_prefix}_pin_{item_id}",
                        icon=material_icon("pin"),
                    ):
                        _toggle_pin(user, asset_type, item_id, is_pinned, locale=locale)
                        st.rerun()


def _render_table_hits(
    user: AuthenticatedUser,
    matched_tbl: list[dict],
    *,
    table_count: int,
    offset: int,
    locale: str,
) -> None:
    if not matched_tbl:
        return
    render_eyebrow(t("search.datasets_heading", locale=locale, count=format_number_locale(table_count, locale=locale)))
    if table_count > _DATASET_PAGE_SIZE:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(
                t(
                    "search.datasets_page",
                    locale=locale,
                    start=format_number_locale(offset + 1, locale=locale),
                    end=format_number_locale(offset + len(matched_tbl), locale=locale),
                    total=format_number_locale(table_count, locale=locale),
                )
            )
            st.button(
                t("search.datasets_previous", locale=locale),
                key="search_dataset_previous",
                disabled=offset == 0,
                on_click=st.session_state.update,
                args=({"portal_dataset_offset": offset - _DATASET_PAGE_SIZE},),
            )
            st.button(
                t("search.datasets_next", locale=locale),
                key="search_dataset_next",
                disabled=offset + len(matched_tbl) >= table_count,
                on_click=st.session_state.update,
                args=({"portal_dataset_offset": offset + _DATASET_PAGE_SIZE},),
            )

    for tbl in matched_tbl:
        full_name = tbl["full_name"]
        with st.container(key=f"portal_record_table_{full_name}"):
            domain = format_domain(tbl.get("domain") or tbl.get("schema_name") or "—", locale=locale)
            dq_score = tbl.get("dq_score")
            dq_status = tbl.get("dq_status")
            dq_text = f"{dq_score} ({dq_status})" if dq_score and dq_status else str(dq_score or dq_status or "—")

            render_editorial_card_body(
                eyebrow=domain,
                title=tbl.get(f"business_name_{locale}") or format_table_title(full_name),
                badge=(f"{t('search.col_quality', locale=locale)}: {dq_text}", "granted", "check"),
                meta_lines=[full_name],
            )
            st.write(tbl.get(f"business_definition_{locale}") or tbl.get("table_description") or "—")
            if (match_key := {"Column": "matched_column", "Glossary": "matched_glossary"}.get(tbl.get("match_type"))) and tbl.get("name"):
                st.caption(t(f"search.{match_key}", locale=locale, name=tbl["name"]))
            with st.container(horizontal=True, gap="small"):
                if st.button(
                    t("search.definition_btn", locale=locale),
                    key=f"srch_def_{full_name}",
                    type="primary",
                    icon=material_icon("book"),
                ):
                    open_table_preview(full_name)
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


def render_search(user: AuthenticatedUser, *, locale: str) -> None:
    """Keep search interactions local while checking the session on every fragment rerun."""
    render_guarded_fragment(_render_search, user, locale=locale)


def _render_search(user: AuthenticatedUser, locale: str, refresh: Refresh) -> None:
    """Render Unified Search across Power BI + Data Dictionary without rerun telemetry spam."""
    render_section_header(
        t("nav.search", locale=locale),
        eyebrow=t("search.eyebrow", locale=locale),
        level=1,
    )
    query, cur_scope, include_disc = _render_search_filters(locale=locale)

    stripped = query.strip()
    if not stripped:
        st.info(t("search.initial_prompt", locale=locale))
        return

    groups = user.effective_groups
    catalog = read_search_catalog() if cur_scope != "tables" else None
    pins, _ = get_user_preferences(user.oid, catalog=catalog)
    needle = stripped.lower()
    matched_ws = []
    matched_db = []
    if cur_scope != "tables":
        pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
        pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}
        all_ws = list_authorized_workspaces(groups, include_discoverable=include_disc, pinned_ids=pinned_ws, catalog=catalog)
        all_db = list_authorized_dashboards(groups, include_discoverable=include_disc, pinned_ids=pinned_db, catalog=catalog)
        matched_ws = [
            w for w in all_ws
            if needle in w["name"].lower() or needle in w["description"].lower() or needle in w["domain"].lower()
        ]
        matched_db = [
            d for d in all_db
            if needle in d["name"].lower()
            or needle in d["description"].lower()
            or needle in d["domain"].lower()
            or any(needle in tag.lower() for tag in d.get("tags", []))
            or any(needle in tbl.lower() for tbl in d.get("linked_tables", []))
        ]

    matched_tbl = []
    table_count = 0
    dictionary_unavailable = False
    page_sig = (needle, user.oid, tuple(groups))
    if st.session_state.get("portal_dataset_page_sig") != page_sig:
        st.session_state["portal_dataset_page_sig"] = page_sig
        st.session_state["portal_dataset_offset"] = 0
    offset = st.session_state["portal_dataset_offset"]
    if cur_scope != "pbi":
        pinned_tbl = {p["asset_id"] for p in pins if p["asset_type"] == "table"}
        async def _load_search_page():
            tok = await dictionary_access_token(user)
            return await search_table_page(
                stripped,
                groups,
                bearer_token=tok,
                is_simulating=user.is_simulating,
                pinned_ids=pinned_tbl,
                offset=offset,
                limit=_DATASET_PAGE_SIZE,
            )

        with measure(Operation.PORTAL_SEARCH) as sample:
            page = run_async(_load_search_page())
            sample.failed = page is None
            sample.items = 0 if page is None else len(page.results)
        if page is None:
            dictionary_unavailable = True
            st.warning(t("app.dictionary_unavailable", locale=locale))
        else:
            matched_tbl = page.results
            table_count = page.total_count
            if offset and offset >= table_count:
                st.session_state["portal_dataset_offset"] = 0
                refresh()

    total = len(matched_ws) + len(matched_db) + table_count
    search_sig = (page_sig, cur_scope, include_disc)
    if not dictionary_unavailable and st.session_state.get("portal_last_logged_search") != search_sig:
        log_ui_event(user, "search", query_text=stripped, results_count=total)
        st.session_state["portal_last_logged_search"] = search_sig

    if total == 0:
        if not dictionary_unavailable:
            _render_empty_search(stripped, locale=locale)
        return

    msg_key = "search.results_live_one" if total == 1 else "search.results_live_many"
    st.caption(t(msg_key, locale=locale, count=format_number_locale(total, locale=locale), query=stripped))

    _render_pbi_hit_grid(
        user,
        matched_db,
        heading_key="search.dashboards_heading",
        asset_type="dashboard",
        card_prefix="portal_card_srch_db_",
        id_key="dashboard_id",
        url_key="embed_or_deep_url",
        open_key="workspaces.open_pbi",
        pin_prefix="srch_db",
        locale=locale,
    )
    _render_pbi_hit_grid(
        user,
        matched_ws,
        heading_key="search.workspaces_heading",
        asset_type="workspace",
        card_prefix="portal_card_srch_ws_",
        id_key="workspace_id",
        url_key="workspace_url",
        open_key="workspaces.open_workspace",
        pin_prefix="srch_ws",
        locale=locale,
    )
    _render_table_hits(user, matched_tbl, table_count=table_count, offset=offset, locale=locale)

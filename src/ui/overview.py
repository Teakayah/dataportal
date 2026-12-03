"""Portal home with catalog search, featured dashboards, and a personal reference shelf."""
from __future__ import annotations

from typing import Any

import streamlit as st

from src.auth import AuthenticatedUser
from src.config import get_dd_app_url
from src.db import (
    delete_preference,
    get_user_preferences,
    list_announcements_for_groups,
    list_authorized_dashboards,
    list_authorized_workspaces,
    upsert_preference,
)
from src.platform_auth import dictionary_access_token
from src.services.dd_client import list_authorized_tables
from src.services.demo_handoff import dictionary_handoff_url
from src.ui.i18n import (
    format_date_locale,
    format_department,
    format_domain,
    format_number_locale,
    t,
)
from src.ui.state import log_ui_event, run_async


def _navigate(tab: str) -> None:
    st.session_state["portal_tab"] = tab


def _open_search(query: str) -> None:
    st.session_state["portal_search_query"] = query
    _navigate("search")


def _open_table(table: str) -> None:
    st.session_state["portal_selected_table"] = table
    _navigate("workspaces")


def _table_label(full_name: str) -> str:
    return full_name.rsplit(".", 1)[-1].replace("_", " ").capitalize()


def _render_search_banner(
    counts: tuple[int, int, int | None],
    dictionary_url: str,
    *,
    locale: str,
) -> None:
    with st.container(key="portal_hero"):
        st.title(t("overview.headline", locale=locale), anchor=False)
        st.write(t("overview.lead", locale=locale))
        with st.form("portal_home_search", border=False):
            field, action = st.columns([6, 1], vertical_alignment="bottom")
            query = field.text_input(
                t("a11y.unified_search_label", locale=locale),
                placeholder=t("overview.search_placeholder", locale=locale),
                label_visibility="collapsed",
            )
            if action.form_submit_button(t("search.submit", locale=locale), type="primary", width="stretch"):
                if query.strip():
                    _open_search(query.strip())
                    st.rerun()

        with st.container(key="portal_topics", horizontal=True, vertical_alignment="center", gap="small"):
            st.caption(t("overview.popular_topics", locale=locale), width="content")
            for query_term, key in (
                ("grants", "grants"), ("encumbrances", "encumbrances"),
                ("okr", "okrs"), ("employees", "employees"),
            ):
                st.button(
                    t(f"overview.topic_{key}", locale=locale),
                    key=f"ov_topic_{query_term}",
                    on_click=_open_search,
                    args=(query_term,),
                )

        with st.container(key="portal_hero_meta", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            counts_text = []
            for key, count in zip(("workspaces", "dashboards", "datasets"), counts, strict=True):
                if count is None:
                    continue
                unit_key = f"overview.stats_{key}_{'one' if count == 1 else 'many'}"
                counts_text.append(f"**{format_number_locale(count, locale=locale)}** {t(unit_key, locale=locale)}")
            st.caption(" · ".join(counts_text), width="content")
            with st.container(horizontal=True, width="content"):
                st.button(t("pillar.3.cta", locale=locale), key="ov_goto_assistant", on_click=_navigate, args=("assistant",))
                st.link_button(t("overview.open_dictionary", locale=locale), dictionary_url)

    if counts[2] is None:
        st.warning(t("app.dictionary_unavailable", locale=locale))


def _toggle_dashboard_pin(user: AuthenticatedUser, dashboard_id: str, pinned: bool) -> None:
    if pinned:
        delete_preference(user.oid, "dashboard", dashboard_id, "pin")
    else:
        upsert_preference(user.oid, "dashboard", dashboard_id, "pin")
        log_ui_event(user, "dashboard_open", asset_type="dashboard", asset_id=dashboard_id)


def _render_featured(
    user: AuthenticatedUser,
    dashboards: list[dict[str, Any]],
    tables: dict[str, dict[str, Any]],
    *,
    locale: str,
) -> None:
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.header(t("overview.featured_title", locale=locale), anchor=False, width="content")
        st.button(t("overview.all_dashboards", locale=locale), key="ov_all_dashboards", on_click=_navigate, args=("workspaces",))

    featured = [dashboard for dashboard in dashboards if dashboard.get("is_featured")] or dashboards[:3]
    if not featured:
        st.caption(t("overview.no_featured", locale=locale))
    for dash in featured:
        dashboard_id = dash["dashboard_id"]
        with st.container(key=f"portal_featured_{dashboard_id}"):
            domain = format_domain(dash["domain"], locale=locale)
            workspace_name = dash.get("workspace_name")
            st.caption(f"{domain} · {workspace_name}" if workspace_name else domain)
            st.subheader(dash["name"], anchor=False)
            st.write(dash["description"])
            linked_tables = [name for name in dash.get("linked_tables", ()) if name in tables]
            if linked_tables:
                with st.container(horizontal=True, gap="small"):
                    for name in linked_tables:
                        st.button(
                            _table_label(name),
                            key=f"ov_linked_{dashboard_id}_{name}",
                            help=name,
                            on_click=_open_table,
                            args=(name,),
                        )
            with st.container(horizontal=True, gap="small"):
                if dash.get("embed_or_deep_url"):
                    st.link_button(t("workspaces.open_pbi", locale=locale), dash["embed_or_deep_url"])
                is_pinned = dash["is_pinned"]
                st.button(
                    t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                    key=f"ov_feat_pin_{dashboard_id}",
                    on_click=_toggle_dashboard_pin,
                    args=(user, dashboard_id, is_pinned),
                )


def _render_shelf(
    user: AuthenticatedUser,
    pins: list[dict[str, Any]],
    recents: list[dict[str, Any]],
    workspaces: dict[str, dict[str, Any]],
    dashboards: dict[str, dict[str, Any]],
    tables: dict[str, dict[str, Any]],
    *,
    locale: str,
) -> None:
    st.header(t("overview.shelf_title", locale=locale), anchor=False)
    by_type = {"workspace": workspaces, "dashboard": dashboards, "table": tables}
    visible_pins = [item for item in pins if item["asset_id"] in by_type.get(item["asset_type"], {})]
    if not visible_pins:
        st.caption(t("shelf.empty", locale=locale))
    for item in visible_pins:
        atype, aid = item["asset_type"], item["asset_id"]
        asset = by_type[atype][aid]
        title = _table_label(aid) if atype == "table" else asset["name"]
        with st.container(key=f"portal_shelf_{atype}_{aid}"):
            st.caption(t(f"shelf.asset.{atype}", locale=locale))
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                if atype == "table":
                    st.button(title, key=f"pin_open_{atype}_{aid}", help=aid, on_click=_open_table, args=(aid,))
                elif atype == "dashboard" and (url := asset.get("embed_or_deep_url")):
                    st.link_button(title, url)
                elif atype == "workspace" and (url := asset.get("workspace_url")):
                    st.link_button(title, url)
                else:
                    st.text(title, width="content")
                st.button(
                    t("workspaces.pinned", locale=locale),
                    key=f"pin_rm_{atype}_{aid}",
                    help=t("shelf.remove", locale=locale, item=title),
                    on_click=delete_preference,
                    args=(user.oid, atype, aid, "pin"),
                )

    department = format_department(user.department, locale=locale)
    department_tables = [
        name for name, table in tables.items()
        if str(table.get("domain") or "").casefold() == user.department.casefold()
    ]
    if department_tables:
        st.header(t("shelf.definitions_title", locale=locale, department=department), anchor=False)
        st.caption(t("shelf.definitions_help", locale=locale))
        with st.container(horizontal=True, gap="small"):
            for name in sorted(department_tables)[:5]:
                st.button(
                    _table_label(name), key=f"ov_definition_{name}", help=name, on_click=_open_table, args=(name,),
                )

    st.header(t("overview.recent_title", locale=locale), anchor=False)
    visible_recents = [item for item in recents if item["asset_id"] in by_type.get(item["asset_type"], {})]
    if not visible_recents:
        st.caption(t("overview.no_recents", locale=locale))
    for item in visible_recents[:6]:
        asset_type, asset_id = item["asset_type"], item["asset_id"]
        asset = by_type[asset_type][asset_id]
        name = _table_label(asset_id) if asset_type == "table" else asset["name"]
        st.text(name)


def render_overview(user: AuthenticatedUser, *, locale: str) -> None:
    """Render the role-filtered home page from the portal and Dictionary catalogs."""
    groups = user.effective_groups
    pins, recents = get_user_preferences(user.oid)
    pinned = {
        kind: {p["asset_id"] for p in pins if p["asset_type"] == kind}
        for kind in ("workspace", "dashboard", "table")
    }

    workspaces = list_authorized_workspaces(groups, include_discoverable=False, pinned_ids=pinned["workspace"])
    dashboards = list_authorized_dashboards(groups, include_discoverable=False, pinned_ids=pinned["dashboard"])
    tables = run_async(
        list_authorized_tables(
            groups,
            bearer_token=run_async(dictionary_access_token(user)),
            is_simulating=user.is_simulating,
            pinned_ids=pinned["table"],
        )
    )
    table_map = {table["full_name"]: table for table in tables or []}
    visible_workspaces = {ws["workspace_id"]: ws for ws in workspaces if ws["has_access"]}
    visible_dashboards = {dash["dashboard_id"]: dash for dash in dashboards if dash["has_access"]}
    dictionary_url = dictionary_handoff_url(is_simulating=user.is_simulating) or get_dd_app_url()
    _render_search_banner(
        (len(visible_workspaces), len(visible_dashboards), len(table_map) if tables is not None else None),
        dictionary_url,
        locale=locale,
    )

    featured, shelf = st.columns([5, 3], gap="large")
    with featured, st.container(key="portal_featured_section"):
        _render_featured(user, list(visible_dashboards.values()), table_map, locale=locale)
        notices = list_announcements_for_groups(groups)
        if notices:
            st.header(t("overview.announcements_title", locale=locale), anchor=False)
            for ann in notices:
                with st.container(key=f"portal_notice_{ann['announcement_id']}"):
                    category = t(f"admin.cat_{ann['category']}", locale=locale)
                    date = format_date_locale(ann["created_at"], locale=locale) if ann.get("created_at") else ""
                    st.caption(f"{category} · {date}" if date else category)
                    st.subheader(ann["title"], anchor=False)
                    st.write(ann["body"])
    with shelf, st.container(key="portal_shelf_section"):
        _render_shelf(user, pins, recents, visible_workspaces, visible_dashboards, table_map, locale=locale)

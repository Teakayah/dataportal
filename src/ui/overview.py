"""Portal home with catalog search, 3-pillar guide, featured dashboards, and a personal reference shelf."""
from __future__ import annotations

from typing import Any

import streamlit as st
from platform_ui.components import (
    badge_html,
    render_drawer_header,
    render_editorial_card_body,
    render_eyebrow,
    render_kbd_hint,
    render_notice_strip,
    render_pillar_header_html,
    render_section_header,
)
from platform_ui.icons import material_icon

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
    format_table_title,
    t,
)
from src.ui.state import (
    push_toast,
    run_async,
    sync_tab_to_query_params,
    tracked_asset_url,
)


def _navigate(tab: str) -> None:
    st.session_state["portal_tab"] = tab
    sync_tab_to_query_params(tab)


def _open_search(query: str) -> None:
    st.session_state["portal_search_query"] = query
    st.session_state["portal_pending_search_query"] = query
    st.session_state["portal_last_logged_search"] = None
    _navigate("search")


def _open_table_modal(table: str) -> None:
    """Open the dataset definition modal in place on Overview without switching tabs."""
    st.session_state["portal_access_target"] = None
    st.session_state["portal_selected_table"] = table
    st.session_state["portal_last_logged_table"] = None


def _render_search_banner(
    user: AuthenticatedUser,
    counts: tuple[int, int, int | None],
    dictionary_url: str,
    *,
    locale: str,
) -> None:
    dept_label = format_department(user.department, locale=locale)
    with st.container(key="portal_hero"):
        top_l, top_r = st.columns([5, 1], vertical_alignment="center")
        with top_l:
            render_eyebrow(f"{t('overview.eyebrow', locale=locale)} · {dept_label}")
        with top_r:
            render_kbd_hint("⌘K")
        st.title(t("overview.headline", locale=locale), anchor=False)
        st.write(t("overview.lead", locale=locale))
        with st.form("portal_home_search", border=False):
            field, action = st.columns([6, 1], vertical_alignment="bottom")
            query = field.text_input(
                t("a11y.unified_search_label", locale=locale),
                placeholder=t("overview.search_placeholder", locale=locale),
                label_visibility="collapsed",
            )
            if action.form_submit_button(
                t("search.submit", locale=locale),
                type="primary",
                icon=material_icon("search"),
                width="stretch",
            ):
                if query.strip():
                    _open_search(query.strip())
                    st.rerun()

        with st.container(key="portal_topics", horizontal=True, vertical_alignment="center", gap="small"):
            st.caption(t("overview.popular_topics", locale=locale), width="content")
            for query_term, key in (
                ("grant", "grants"),
                ("encumbrance", "encumbrances"),
                ("okr", "okrs"),
                ("employees", "employees"),
            ):
                st.button(
                    t(f"overview.topic_{key}", locale=locale),
                    key=f"ov_topic_{query_term}",
                    icon=material_icon("tag"),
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
                st.button(
                    t("pillar.3.cta", locale=locale),
                    key="ov_goto_assistant",
                    icon=material_icon("compass"),
                    on_click=_navigate,
                    args=("assistant",),
                )
                tracked_dd = tracked_asset_url(
                    "app",
                    "datadictionary",
                    dictionary_url,
                    is_simulating=user.is_simulating,
                )
                if tracked_dd:
                    with st.container(key="ov_open_dict_cta", width="content"):
                        st.link_button(
                            t("overview.open_dictionary", locale=locale),
                            tracked_dd,
                            icon=material_icon("book"),
                        )

    if counts[2] is None:
        st.warning(t("app.dictionary_unavailable", locale=locale))


def _render_pillars(user: AuthenticatedUser, dictionary_url: str, *, locale: str) -> None:
    render_section_header(
        t("pillar.section_title", locale=locale),
        eyebrow=t("pillar.section_eyebrow", locale=locale),
        level=2,
    )
    tracked_dd = tracked_asset_url(
        "app",
        "datadictionary",
        dictionary_url,
        is_simulating=user.is_simulating,
    )
    c1, c2, c3 = st.columns(3, gap="medium")
    with c1, st.container(key="portal_pillar_1"):
        st.html(
            render_pillar_header_html(
                t("overview.pillar_label_1", locale=locale),
                t("pillar.1.title", locale=locale),
                t("pillar.1.desc", locale=locale),
            )
        )
        st.button(
            t("pillar.1.cta", locale=locale),
            key="ov_pillar_ws",
            icon=material_icon("arrow"),
            on_click=_navigate,
            args=("workspaces",),
        )
    with c2, st.container(key="portal_pillar_2"):
        st.html(
            render_pillar_header_html(
                t("overview.pillar_label_2", locale=locale),
                t("pillar.2.title", locale=locale),
                t("pillar.2.desc", locale=locale),
            )
        )
        if tracked_dd:
            st.link_button(
                t("pillar.2.cta", locale=locale),
                tracked_dd,
                icon=material_icon("external"),
            )
    with c3, st.container(key="portal_pillar_3"):
        st.html(
            render_pillar_header_html(
                t("overview.pillar_label_3", locale=locale),
                t("pillar.3.title", locale=locale),
                t("pillar.3.desc", locale=locale),
            )
        )
        st.button(
            t("pillar.3.cta", locale=locale),
            key="ov_pillar_assistant",
            icon=material_icon("arrow"),
            on_click=_navigate,
            args=("assistant",),
        )


def _toggle_pin(
    user: AuthenticatedUser,
    asset_type: str,
    asset_id: str,
    pinned: bool,
    *,
    locale: str,
) -> None:
    if pinned:
        delete_preference(user.oid, asset_type, asset_id, "pin")
        push_toast(t("shelf.toast_removed", locale=locale), icon=material_icon("pin"))
    else:
        upsert_preference(user.oid, asset_type, asset_id, "pin")
        push_toast(t("shelf.toast_pinned", locale=locale), icon=material_icon("pin"))


def _render_featured(
    user: AuthenticatedUser,
    dashboards: list[dict[str, Any]],
    tables: dict[str, dict[str, Any]],
    *,
    locale: str,
) -> None:
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.header(t("overview.featured_title", locale=locale), anchor=False, width="content")
        st.button(
            t("overview.all_dashboards", locale=locale),
            key="ov_all_dashboards",
            icon=material_icon("arrow"),
            on_click=_navigate,
            args=("workspaces",),
        )

    featured = [dashboard for dashboard in dashboards if dashboard.get("is_featured")] or dashboards[:3]
    if not featured:
        st.caption(t("overview.no_featured", locale=locale))
    for dash in featured:
        dashboard_id = dash["dashboard_id"]
        with st.container(key=f"portal_featured_{dashboard_id}"):
            domain = format_domain(dash["domain"], locale=locale)
            workspace_name = dash.get("workspace_name")
            meta_lbl = f"{domain} · {workspace_name}" if workspace_name else domain
            render_editorial_card_body(
                eyebrow=meta_lbl,
                title=dash["name"],
                description=dash["description"],
                badge=(t("overview.included_access", locale=locale), "granted", "check"),
            )
            linked_tables = [name for name in dash.get("linked_tables", ()) if not tables or name in tables]
            if linked_tables:
                with st.container(horizontal=True, gap="small"):
                    for name in linked_tables:
                        st.button(
                            format_table_title(name),
                            key=f"ov_linked_{dashboard_id}_{name}",
                            help=name,
                            icon=material_icon("book"),
                            on_click=_open_table_modal,
                            args=(name,),
                        )
            with st.container(horizontal=True, gap="small"):
                tracked_url = tracked_asset_url(
                    "dashboard",
                    dashboard_id,
                    dash.get("embed_or_deep_url"),
                    is_simulating=user.is_simulating,
                )
                if tracked_url:
                    st.link_button(
                        t("workspaces.open_pbi", locale=locale),
                        tracked_url,
                        type="primary",
                        icon=material_icon("external"),
                    )
                is_pinned = bool(dash["is_pinned"])
                st.button(
                    t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                    key=f"ov_feat_pin_{dashboard_id}",
                    icon=material_icon("pin"),
                    on_click=_toggle_pin,
                    args=(user, "dashboard", dashboard_id, is_pinned),
                    kwargs={"locale": locale},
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
    by_type = {"workspace": workspaces, "dashboard": dashboards, "table": tables}
    visible_pins = [item for item in pins if item["asset_id"] in by_type.get(item["asset_type"], {})]
    with st.container(key="portal_card_shelf_pins"):
        render_drawer_header(
            t("overview.shelf_title", locale=locale),
            icon="pin",
            count=len(visible_pins),
            locale=locale,
        )
        if not visible_pins:
            st.caption(t("shelf.empty", locale=locale))
        for item in visible_pins:
            atype, aid = item["asset_type"], item["asset_id"]
            asset = by_type[atype][aid]
            title = format_table_title(aid) if atype == "table" else asset["name"]
            with st.container(key=f"portal_shelf_{atype}_{aid}"):
                st.html(badge_html(t(f"shelf.asset.{atype}", locale=locale), variant="info"))
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    if atype == "table":
                        st.button(
                            title,
                            key=f"pin_open_{atype}_{aid}",
                            help=aid,
                            icon=material_icon("book"),
                            on_click=_open_table_modal,
                            args=(aid,),
                        )
                    elif atype == "dashboard":
                        tracked = tracked_asset_url(
                            "dashboard",
                            aid,
                            asset.get("embed_or_deep_url"),
                            is_simulating=user.is_simulating,
                        )
                        if tracked:
                            st.link_button(title, tracked, icon=material_icon("external"))
                        else:
                            st.text(title, width="content")
                    elif atype == "workspace":
                        tracked = tracked_asset_url(
                            "workspace",
                            aid,
                            asset.get("workspace_url"),
                            is_simulating=user.is_simulating,
                        )
                        if tracked:
                            st.link_button(title, tracked, icon=material_icon("external"))
                        else:
                            st.text(title, width="content")
                    st.button(
                        "",
                        key=f"pin_rm_{atype}_{aid}",
                        help=t("shelf.remove", locale=locale, item=title),
                        icon=material_icon("x"),
                        on_click=_toggle_pin,
                        args=(user, atype, aid, True),
                        kwargs={"locale": locale},
                    )

    department = format_department(user.department, locale=locale)
    dept_tables = [
        name
        for name, table in tables.items()
        if str(table.get("domain") or "").casefold() == user.department.casefold()
    ]
    display_tables = sorted(dept_tables or tables.keys())[:5]
    if display_tables:
        with st.container(key="portal_card_shelf_defs"):
            render_eyebrow(t("shelf.definitions_title", locale=locale, department=department), icon="book")
            st.caption(t("shelf.definitions_help", locale=locale))
            pinned_table_ids = {p["asset_id"] for p in pins if p["asset_type"] == "table"}
            for name in display_tables:
                is_tbl_pinned = name in pinned_table_ids
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    st.button(
                        format_table_title(name),
                        key=f"ov_definition_{name}",
                        help=str(tables[name].get("table_description") or name),
                        icon=material_icon("book"),
                        on_click=_open_table_modal,
                        args=(name,),
                    )
                    st.button(
                        "",
                        key=f"ov_def_pin_{name}",
                        help=t("shelf.unpin" if is_tbl_pinned else "shelf.pin", locale=locale, item=format_table_title(name)),
                        icon=material_icon("pin"),
                        type="primary" if is_tbl_pinned else "secondary",
                        on_click=_toggle_pin,
                        args=(user, "table", name, is_tbl_pinned),
                        kwargs={"locale": locale},
                    )

    visible_recents = [item for item in recents if item["asset_id"] in by_type.get(item["asset_type"], {})]
    with st.container(key="portal_card_shelf_recent"):
        render_eyebrow(t("overview.recent_title", locale=locale), icon="clock")
        if not visible_recents:
            st.caption(t("overview.no_recents", locale=locale))
        for item in visible_recents[:4]:
            asset_type, asset_id = item["asset_type"], item["asset_id"]
            asset = by_type[asset_type][asset_id]
            name = format_table_title(asset_id) if asset_type == "table" else asset["name"]
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                st.html(badge_html(t(f"shelf.asset.{asset_type}", locale=locale)), width="content")
                if asset_type == "table":
                    st.button(
                        name,
                        key=f"ov_rec_{asset_type}_{asset_id}",
                        icon=material_icon("book"),
                        on_click=_open_table_modal,
                        args=(asset_id,),
                    )
                elif asset_type == "dashboard":
                    tracked = tracked_asset_url(
                        "dashboard",
                        asset_id,
                        asset.get("embed_or_deep_url"),
                        is_simulating=user.is_simulating,
                    )
                    if tracked:
                        st.link_button(name, tracked, icon=material_icon("external"))
                    else:
                        st.text(name, width="content")
                elif asset_type == "workspace":
                    tracked = tracked_asset_url(
                        "workspace",
                        asset_id,
                        asset.get("workspace_url"),
                        is_simulating=user.is_simulating,
                    )
                    if tracked:
                        st.link_button(name, tracked, icon=material_icon("external"))
                    else:
                        st.text(name, width="content")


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
        user,
        (len(visible_workspaces), len(visible_dashboards), len(table_map) if tables is not None else None),
        dictionary_url,
        locale=locale,
    )
    _render_pillars(user, dictionary_url, locale=locale)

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
                    render_notice_strip(
                        ann["body"],
                        title=ann["title"],
                        badge=category,
                        badge_variant="accent",
                        icon="activity",
                        meta=date or None,
                    )
    with shelf, st.container(key="portal_shelf_section"):
        _render_shelf(user, pins, recents, visible_workspaces, visible_dashboards, table_map, locale=locale)

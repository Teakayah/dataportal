"""Dashboards & Workspaces catalog view with domain pills, 2-col card grids, and in-place modals."""
from __future__ import annotations

from typing import Any

import streamlit as st
from platform_ui.components import (
    render_editorial_card_body,
    render_editorial_table,
    render_eyebrow,
    render_section_header,
)
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.db import (
    delete_preference,
    get_user_preferences,
    list_access_requests,
    list_authorized_dashboards,
    list_authorized_workspaces,
    upsert_preference,
)
from src.ui.i18n import (
    format_domain,
    format_group_list,
    format_number_locale,
    format_report_type,
    format_table_title,
    t,
)
from src.ui.state import push_toast, tracked_asset_url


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


def _render_workspace_card(
    user: AuthenticatedUser,
    ws: dict[str, Any],
    *,
    ws_filter: str | None,
    locale: str,
) -> None:
    ws_id = ws["workspace_id"]
    is_filtered = ws_filter == ws_id
    container_key = f"portal_card_feat_ws_{ws_id}" if is_filtered else f"portal_card_ws_{ws_id}"
    with st.container(key=container_key):
        db_count = int(ws.get("dashboard_count") or 0)
        owner_key = "workspaces.owner_dashboards_one" if db_count == 1 else "workspaces.owner_dashboards_many"
        meta_lines = [
            t(
                owner_key,
                locale=locale,
                owner=ws["steward_email"],
                count=format_number_locale(db_count, locale=locale),
            )
        ]
        if ws["has_access"]:
            granted_groups = format_group_list(ws.get("granted_via") or (), locale=locale)
            if granted_groups:
                meta_lines.append(t("workspaces.shared_with", locale=locale, groups=granted_groups))
        else:
            req_groups = format_group_list(ws.get("required_groups") or (), locale=locale)
            if req_groups:
                meta_lines.append(t("workspaces.steward_review_with_groups", locale=locale, groups=req_groups))
            else:
                meta_lines.append(t("workspaces.steward_review_required", locale=locale))

        badge_lbl = t("workspaces.granted" if ws["has_access"] else "workspaces.restricted", locale=locale)
        render_editorial_card_body(
            eyebrow=format_domain(ws["domain"], locale=locale),
            title=ws["name"],
            description=ws["description"],
            badge=(
                badge_lbl,
                "granted" if ws["has_access"] else "restricted",
                "check" if ws["has_access"] else "lock",
            ),
            meta_lines=meta_lines,
        )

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
                    key=f"ws_req_{ws_id}",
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

            if st.button(
                t("workspaces.show_all" if is_filtered else "workspaces.filter_reports", locale=locale),
                key=f"ws_filt_{ws_id}",
                type="primary" if is_filtered else "secondary",
                icon=material_icon("filter"),
            ):
                st.session_state["portal_workspace_filter"] = None if is_filtered else ws_id
                st.rerun()

            is_pinned = bool(ws["is_pinned"])
            if st.button(
                t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                key=f"ws_pin_{ws_id}",
                icon=material_icon("pin"),
            ):
                _toggle_pin(user, "workspace", ws_id, is_pinned, locale=locale)
                st.rerun()


def _render_dashboard_card(
    user: AuthenticatedUser,
    db: dict[str, Any],
    *,
    locale: str,
) -> None:
    db_id = db["dashboard_id"]
    container_key = f"portal_card_feat_db_{db_id}" if db.get("is_featured") else f"portal_card_db_{db_id}"
    with st.container(key=container_key):
        rtype = format_report_type(db.get("report_type") or "Report", locale=locale)
        badge_lbl = t("workspaces.granted" if db["has_access"] else "workspaces.restricted", locale=locale)
        refresh_meta = t(
            "workspaces.refreshes",
            locale=locale,
            workspace=db.get("workspace_name") or db["workspace_id"],
            cadence=db["refresh_cadence"],
        )
        render_editorial_card_body(
            eyebrow=f"{format_domain(db['domain'], locale=locale)} · {rtype}",
            title=db["name"],
            description=db["description"],
            badge=(
                badge_lbl,
                "granted" if db["has_access"] else "restricted",
                "check" if db["has_access"] else "lock",
            ),
            meta_lines=[refresh_meta],
        )

        linked_tables = list(db.get("linked_tables") or ())
        if linked_tables:
            st.caption(t("workspaces.underlying_definitions", locale=locale))
            with st.container(horizontal=True, gap="small"):
                for idx, tbl in enumerate(linked_tables):
                    btn_key = f"db_tbl_{db_id}" if idx == 0 else f"db_tbl_{db_id}_{idx}"
                    if st.button(
                        format_table_title(tbl),
                        key=btn_key,
                        help=tbl,
                        icon=material_icon("book"),
                    ):
                        st.session_state["portal_access_target"] = None
                        st.session_state["portal_selected_table"] = tbl
                        st.session_state["portal_last_logged_table"] = None
                        st.rerun()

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
                    key=f"db_req_{db_id}",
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

            is_pinned = bool(db["is_pinned"])
            if st.button(
                t("workspaces.pinned" if is_pinned else "workspaces.pin", locale=locale),
                key=f"db_pin_{db_id}",
                icon=material_icon("pin"),
            ):
                _toggle_pin(user, "dashboard", db_id, is_pinned, locale=locale)
                st.rerun()


def render_workspaces(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Dashboards & Workspaces with domain pills, responsive 2-col cards, and modal dialogs."""
    render_section_header(
        t("workspaces.title", locale=locale),
        eyebrow=t("workspaces.eyebrow", locale=locale),
        level=1,
    )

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

    all_workspaces = list_authorized_workspaces(groups, include_discoverable=include_disc, pinned_ids=pinned_ws)
    all_dashboards = list_authorized_dashboards(
        groups,
        include_discoverable=include_disc,
        pinned_ids=pinned_db,
    )

    domains = sorted({w["domain"] for w in all_workspaces} | {d["domain"] for d in all_dashboards})
    domain_options = ["all"] + domains
    cur_dom = st.session_state.get("portal_domain_filter", "all")
    if cur_dom not in domain_options:
        cur_dom = "all"
        st.session_state["portal_domain_filter"] = "all"

    with st.container(key="portal_domain_pills", horizontal=True, gap="small"):
        for dom in domain_options:
            lbl = t("workspaces.all_domains", locale=locale) if dom == "all" else format_domain(dom, locale=locale)
            if st.button(
                lbl,
                key=f"ws_dom_pill_{dom}",
                type="primary" if cur_dom == dom else "secondary",
            ):
                st.session_state["portal_domain_filter"] = dom
                st.session_state["portal_workspace_filter"] = None
                st.rerun()

    ws_filter = st.session_state.get("portal_workspace_filter")
    workspaces = [w for w in all_workspaces if cur_dom == "all" or w["domain"] == cur_dom]
    dashboards = [
        d
        for d in all_dashboards
        if (cur_dom == "all" or d["domain"] == cur_dom)
        and (not ws_filter or d["workspace_id"] == ws_filter)
    ]

    render_eyebrow(t("workspaces.workspaces_heading", locale=locale, count=format_number_locale(len(workspaces), locale=locale)))
    if not workspaces:
        st.caption(t("search.empty_title", locale=locale))
    for i in range(0, len(workspaces), 2):
        cols = st.columns(2, gap="medium")
        for col, ws in zip(cols, workspaces[i : i + 2]):
            with col:
                _render_workspace_card(user, ws, ws_filter=ws_filter, locale=locale)

    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        render_eyebrow(t("workspaces.dashboards_heading", locale=locale, count=format_number_locale(len(dashboards), locale=locale)))
        if ws_filter:
            if st.button(
                t("workspaces.clear_workspace_filter", locale=locale),
                key="ws_clear_filter",
                icon=material_icon("x"),
            ):
                st.session_state["portal_workspace_filter"] = None
                st.rerun()

    if not dashboards:
        st.caption(t("overview.no_featured", locale=locale))
    for i in range(0, len(dashboards), 2):
        cols = st.columns(2, gap="medium")
        for col, db in zip(cols, dashboards[i : i + 2]):
            with col:
                _render_dashboard_card(user, db, locale=locale)

    my_reqs = list_access_requests(user_oid=user.oid)
    if my_reqs:
        with st.expander(t("admin.requests_tab", locale=locale), expanded=False):
            headers = [
                t("admin.col_asset", locale=locale),
                t("admin.col_justification", locale=locale),
                t("admin.col_status", locale=locale),
            ]
            rows = []
            for req in my_reqs:
                atype = str(req.get("asset_type") or "workspace")
                aid = str(req.get("asset_id") or "")
                rstatus = str(req.get("status") or "pending")
                rows.append(
                    [
                        {
                            "text": str(req.get("asset_name") or aid),
                            "subtext": f"{t(f'shelf.asset.{atype}', locale=locale)} · {aid}",
                        },
                        str(req.get("justification") or "—"),
                        {
                            "badge": (
                                t(f"admin.status_{rstatus}", locale=locale),
                                "granted" if rstatus == "approved" else ("restricted" if rstatus == "pending" else "accent"),
                                None,
                            )
                        },
                    ]
                )
            render_editorial_table(headers, rows)

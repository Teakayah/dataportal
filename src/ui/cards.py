"""Shared Data Portal asset cards for dashboards, Unity Catalog tables, and stewards."""
from __future__ import annotations

from html import escape
from typing import Any

import streamlit as st
from platform_ui.components import render_editorial_card_body
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.platform_auth import dictionary_access_token
from src.services.dd_client import authorized_link_names, list_authorized_tables
from src.services.demo_handoff import dictionary_table_link
from src.ui.i18n import (
    format_domain,
    format_group_name,
    format_report_type,
    format_table_title,
    t,
)
from src.ui.state import run_async, tracked_asset_url


def load_link_access(user: AuthenticatedUser, names: set[str]) -> set[str]:
    if not names:
        return set()

    async def load():
        token = await dictionary_access_token(user)
        return await authorized_link_names(user.effective_groups, names, token, user.is_simulating)

    return run_async(load())


def load_authorized_tables(
    user: AuthenticatedUser, *, pinned_ids: set[str] | None = None,
) -> list[dict[str, Any]] | None:
    """Load the current user's Dictionary catalog for cards with linked tables."""
    async def load():
        token = await dictionary_access_token(user)
        return await list_authorized_tables(
            user.effective_groups,
            bearer_token=token,
            is_simulating=user.is_simulating,
            pinned_ids=pinned_ids,
        )

    return run_async(load())


def open_table_preview(full_name: str) -> None:
    """Open the dataset definition modal in place without losing the current tab."""
    st.session_state["portal_access_target"] = None
    st.session_state["portal_selected_table"] = full_name
    st.session_state["portal_last_logged_table"] = None
    st.rerun()


def open_access_request(asset_type: str, asset_id: str, name: str) -> None:
    """Open the workspace/dashboard access request dialog for a restricted asset."""
    st.session_state["portal_selected_table"] = None
    st.session_state["portal_access_target"] = {
        "asset_type": asset_type,
        "asset_id": asset_id,
        "name": name,
    }
    st.rerun()


def render_dashboard_action(
    user: AuthenticatedUser,
    db: dict[str, Any],
    *,
    locale: str,
    req_key: str,
    primary_open: bool = True,
) -> None:
    """Render either the tracked Power BI open link or the access request CTA for a dashboard."""
    db_id = db["dashboard_id"]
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
            type="primary" if primary_open else "secondary",
            icon=material_icon("external"),
        )
    elif not db["has_access"] and st.button(
        t("workspaces.request_access", locale=locale),
        key=req_key,
        type="primary",
        icon=material_icon("lock"),
    ):
        open_access_request("dashboard", db_id, db["name"])


def render_dashboard_card(
    user: AuthenticatedUser,
    db: dict[str, Any],
    *,
    locale: str,
    key_prefix: str = "asst",
    show_linked_tables: bool = True,
    show_granted_via: bool = False,
) -> None:
    """Render a full editorial Power BI dashboard card with metadata, linked tables, and CTA."""
    db_id = db["dashboard_id"]
    with st.container(key=f"portal_card_{key_prefix}_db_{db_id}"):
        rtype = format_report_type(db.get("report_type") or "Report", locale=locale)
        ws_name = db.get("workspace_name") or db.get("workspace_id") or ""
        cadence = db.get("refresh_cadence") or ""
        meta_lines: list[str] = []
        if ws_name and cadence:
            meta_lines.append(t("workspaces.refreshes", locale=locale, workspace=ws_name, cadence=cadence))
        if show_granted_via and db["has_access"] and db.get("granted_via"):
            groups = ", ".join(format_group_name(g, locale=locale) for g in db["granted_via"])
            meta_lines.append(t("assistant.access_granted_via", locale=locale, groups=groups))
        if not db["has_access"]:
            meta_lines.append(f"{t('workspaces.steward_review_required', locale=locale)} · {db['steward_email']}")

        render_editorial_card_body(
            eyebrow=f"{format_domain(db['domain'], locale=locale)} · {rtype}",
            title=db["name"],
            description=db["description"],
            badge=(
                t("workspaces.granted" if db["has_access"] else "workspaces.restricted", locale=locale),
                "granted" if db["has_access"] else "restricted",
                "check" if db["has_access"] else "lock",
            ),
            meta_lines=meta_lines,
        )

        linked = list(db.get("linked_tables") or ())
        if show_linked_tables and linked:
            st.caption(t("workspaces.underlying_definitions", locale=locale))
            with st.container(horizontal=True, gap="small"):
                for idx, tbl in enumerate(linked):
                    if st.button(
                        format_table_title(tbl),
                        key=f"{key_prefix}_db_{db_id}_tbl_{idx}_{tbl}",
                        help=tbl,
                        icon=material_icon("book"),
                    ):
                        open_table_preview(tbl)

        render_dashboard_action(user, db, locale=locale, req_key=f"{key_prefix}_req_{db_id}")


def render_table_actions(
    user: AuthenticatedUser,
    full_name: str,
    *,
    locale: str,
    btn_key: str,
    primary_def: bool = False,
) -> None:
    """Render inline Definition modal button + Open in Data Dictionary link for a table."""
    with st.container(horizontal=True, gap="small"):
        if st.button(
            t("search.definition_btn", locale=locale),
            key=btn_key,
            type="primary" if primary_def else "secondary",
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


def render_table_card(
    user: AuthenticatedUser,
    tb: dict[str, Any],
    *,
    locale: str,
    key_prefix: str = "asst",
    primary_def: bool = False,
    api_summary: dict[str, Any] | None = None,
) -> None:
    """Render an editorial Unity Catalog table card with definition preview and dictionary handoff."""
    full_name = tb["full_name"]
    is_api = bool(api_summary or tb.get("api_available"))
    badge = (t("api_ux.available_badge", locale=locale), "granted", "check") if is_api else None
    with st.container(key=f"portal_card_{key_prefix}_tbl_{full_name}"):
        render_editorial_card_body(
            eyebrow=format_domain(str(tb.get("domain") or "Data Dictionary"), locale=locale),
            title=format_table_title(full_name),
            description=tb.get("table_description") or "—",
            badge=badge,
            meta_lines=[full_name],
        )
        render_table_actions(
            user,
            full_name,
            locale=locale,
            btn_key=f"{key_prefix}_tbl_{full_name}",
            primary_def=primary_def,
        )


def render_steward_cards(stewards: list[dict[str, Any]], *, locale: str) -> None:
    """Render editorial data steward contact cards with domain, owned assets, and mailto link."""
    for idx, stw in enumerate(stewards):
        dom = format_domain(stw["domain"], locale=locale)
        email = stw["steward_email"]
        assets = ", ".join(stw["asset_names"])
        with st.container(key=f"portal_card_asst_steward_{idx}"):
            render_editorial_card_body(
                eyebrow=dom,
                title=email,
                description=t("assistant.access_steward_assets", locale=locale, assets=assets) if assets else dom,
            )
            st.markdown(f"[`{escape(email)}`](mailto:{escape(email, quote=True)})")

"""Goal-tailored result renderers and zero-match recovery for Guided Helper."""
from __future__ import annotations

from html import escape
from typing import Any

import streamlit as st
from platform_ui.components import render_editorial_card_body, render_eyebrow
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.services.table_api_client import fetch_authorized_published_apis, table_api_access_token
from src.ui.cards import (
    render_dashboard_action,
    render_dashboard_card,
    render_steward_cards,
    render_table_actions,
    render_table_card,
)
from src.ui.i18n import (
    format_domain,
    format_number_locale,
    format_report_type,
    format_table_title,
    t,
)
from src.ui.state import sync_tab_to_query_params


def _load_published_apis(user: AuthenticatedUser) -> dict[str, dict[str, Any]]:
    return fetch_authorized_published_apis(bearer_token=table_api_access_token(user))


def render_kpi_results(user: AuthenticatedUser, res: dict[str, Any], *, locale: str) -> None:
    """Render Power BI report cards first, with datasets and stewards collapsed below."""
    dashboards = res["dashboards"]
    tables = res["tables"]
    stewards = res["stewards"]
    published_apis = _load_published_apis(user) if tables else {}

    if dashboards:
        render_eyebrow(
            t(
                "assistant.matching_reports",
                locale=locale,
                count=format_number_locale(len(dashboards), locale=locale),
            )
        )
        for db in dashboards:
            render_dashboard_card(user, db, locale=locale, key_prefix="asst_kpi")

    secondary_count = len(tables) + len(stewards)
    if secondary_count:
        label = t(
            "assistant.supporting_datasets_expander",
            locale=locale,
            count=format_number_locale(secondary_count, locale=locale),
        )
        with st.expander(label, expanded=not dashboards):
            if tables:
                render_eyebrow(
                    t(
                        "assistant.verified_datasets",
                        locale=locale,
                        count=format_number_locale(len(tables), locale=locale),
                    )
                )
                for tb in tables:
                    render_table_card(
                        user,
                        tb,
                        locale=locale,
                        key_prefix="asst_kpi_sec",
                        api_summary=published_apis.get(tb["full_name"]),
                    )
            if stewards:
                render_eyebrow(t("assistant.data_stewards", locale=locale))
                render_steward_cards(stewards, locale=locale)


def render_definition_results(user: AuthenticatedUser, res: dict[str, Any], *, locale: str) -> None:
    """Render verified Unity Catalog dataset cards first, with related reports collapsed below."""
    tables = res["tables"]
    dashboards = res["dashboards"]
    stewards = res["stewards"]
    published_apis = _load_published_apis(user) if tables else {}

    if tables:
        render_eyebrow(
            t(
                "assistant.verified_datasets",
                locale=locale,
                count=format_number_locale(len(tables), locale=locale),
            )
        )
        for tb in tables:
            render_table_card(
                user,
                tb,
                locale=locale,
                key_prefix="asst_def",
                primary_def=True,
                api_summary=published_apis.get(tb["full_name"]),
            )

    secondary_count = len(dashboards) + len(stewards)
    if secondary_count:
        label = t(
            "assistant.related_reports_expander",
            locale=locale,
            count=format_number_locale(secondary_count, locale=locale),
        )
        with st.expander(label, expanded=not tables):
            if dashboards:
                render_eyebrow(
                    t(
                        "assistant.matching_reports",
                        locale=locale,
                        count=format_number_locale(len(dashboards), locale=locale),
                    )
                )
                for db in dashboards:
                    render_dashboard_card(user, db, locale=locale, key_prefix="asst_def_sec")
            if stewards:
                render_eyebrow(t("assistant.data_stewards", locale=locale))
                render_steward_cards(stewards, locale=locale)


def _render_lineage_card(
    user: AuthenticatedUser,
    db: dict[str, Any],
    table_by_name: dict[str, dict[str, Any]],
    shown_tables: set[str],
    *,
    locale: str,
) -> None:
    db_id = db["dashboard_id"]
    linked = list(db.get("linked_tables") or ())
    with st.container(key=f"portal_card_asst_lineage_{db_id}"):
        rtype = format_report_type(db.get("report_type") or "Report", locale=locale)
        render_editorial_card_body(
            eyebrow=f"{format_domain(db['domain'], locale=locale)} · {rtype}",
            title=db["name"],
            description=db["description"],
            badge=(
                t("workspaces.granted" if db["has_access"] else "workspaces.restricted", locale=locale),
                "granted" if db["has_access"] else "restricted",
                "check" if db["has_access"] else "lock",
            ),
            meta_lines=[
                t(
                    "workspaces.refreshes",
                    locale=locale,
                    workspace=db.get("workspace_name") or db.get("workspace_id") or "",
                    cadence=db.get("refresh_cadence") or "",
                )
            ],
        )
        if linked:
            st.html(
                f'<div class="portal-lineage-connector"><span>{escape(t("assistant.lineage_feeds_from", locale=locale, count=format_number_locale(len(linked), locale=locale)))}</span></div>'
            )
            for idx, lt in enumerate(linked):
                src = table_by_name.get(lt)
                if src:
                    shown_tables.add(lt)
                src_desc = (src.get("table_description") if src else None) or t(
                    "assistant.lineage_restricted_source", locale=locale
                )
                st.html(
                    '<div class="portal-lineage-source">'
                    f'<strong>{escape(format_table_title(lt))}</strong>'
                    f'<code>{escape(lt)}</code>'
                    f'<span>{escape(src_desc)}</span>'
                    "</div>"
                )
                if src:
                    render_table_actions(
                        user, lt, locale=locale, btn_key=f"asst_lin_{db_id}_{idx}_{lt}"
                    )
        else:
            st.caption(t("assistant.lineage_no_linked_tables", locale=locale))

        render_dashboard_action(
            user, db, locale=locale, req_key=f"asst_lin_req_{db_id}", primary_open=False
        )


def render_lineage_results(user: AuthenticatedUser, res: dict[str, Any], *, locale: str) -> None:
    """Render connected report-to-dataset lineage cards plus extra matched datasets."""
    dashboards = res["dashboards"]
    tables = res["tables"]
    stewards = res["stewards"]
    table_by_name = {tb["full_name"]: tb for tb in tables}
    shown_tables: set[str] = set()

    if dashboards:
        render_eyebrow(
            t(
                "assistant.lineage_heading",
                locale=locale,
                count=format_number_locale(len(dashboards), locale=locale),
            )
        )
        for db in dashboards:
            _render_lineage_card(user, db, table_by_name, shown_tables, locale=locale)

    remaining_tables = [tb for tb in tables if tb["full_name"] not in shown_tables]
    if remaining_tables:
        published_apis = _load_published_apis(user)
        heading_key = "assistant.lineage_extra_datasets" if dashboards else "assistant.verified_datasets"
        render_eyebrow(
            t(
                heading_key,
                locale=locale,
                count=format_number_locale(len(remaining_tables), locale=locale),
            )
        )
        for tb in remaining_tables:
            render_table_card(
                user,
                tb,
                locale=locale,
                key_prefix="asst_lin_extra",
                primary_def=not dashboards,
                api_summary=published_apis.get(tb["full_name"]),
            )

    if stewards:
        with st.expander(
            t(
                "assistant.stewards_expander",
                locale=locale,
                count=format_number_locale(len(stewards), locale=locale),
            ),
            expanded=False,
        ):
            render_steward_cards(stewards, locale=locale)


def render_access_results(user: AuthenticatedUser, res: dict[str, Any], *, locale: str) -> None:
    """Render restricted reports and stewards first, followed by already-granted assets."""
    dashboards = res["dashboards"]
    restricted = [d for d in dashboards if not d["has_access"]]
    granted = [d for d in dashboards if d["has_access"]]
    tables = res["tables"]
    stewards = res["stewards"]

    if restricted:
        render_eyebrow(
            t(
                "assistant.access_restricted_heading",
                locale=locale,
                count=format_number_locale(len(restricted), locale=locale),
            )
        )
        for db in restricted:
            render_dashboard_card(user, db, locale=locale, key_prefix="asst_acc_req", show_linked_tables=False)

    if stewards:
        render_eyebrow(
            t(
                "assistant.access_stewards_heading",
                locale=locale,
                count=format_number_locale(len(stewards), locale=locale),
            )
        )
        render_steward_cards(stewards, locale=locale)

    if granted:
        if restricted or stewards:
            with st.expander(
                t(
                    "assistant.granted_assets_expander",
                    locale=locale,
                    count=format_number_locale(len(granted), locale=locale),
                ),
                expanded=False,
            ):
                for db in granted:
                    render_dashboard_card(
                        user, db, locale=locale, key_prefix="asst_acc_gr", show_linked_tables=False, show_granted_via=True
                    )
        else:
            render_eyebrow(
                t(
                    "assistant.access_granted_heading",
                    locale=locale,
                    count=format_number_locale(len(granted), locale=locale),
                )
            )
            for db in granted:
                render_dashboard_card(
                    user, db, locale=locale, key_prefix="asst_acc_gr", show_linked_tables=False, show_granted_via=True
                )

    if tables:
        published_apis = _load_published_apis(user)
        with st.expander(
            t(
                "assistant.verified_datasets",
                locale=locale,
                count=format_number_locale(len(tables), locale=locale),
            ),
            expanded=not (restricted or granted),
        ):
            for tb in tables:
                render_table_card(
                    user,
                    tb,
                    locale=locale,
                    key_prefix="asst_acc_tbl",
                    api_summary=published_apis.get(tb["full_name"]),
                )


def render_zero_match_recovery(res: dict[str, Any], *, locale: str) -> None:
    """Render one-click recovery buttons when a Guided Helper lookup finds no assets."""
    with st.container(key="portal_card_asst_empty"):
        render_editorial_card_body(
            eyebrow=t("assistant.results_title", locale=locale),
            title=t("assistant.empty_matches_title", locale=locale),
            description=t("assistant.empty_matches_hint", locale=locale),
        )
        with st.container(horizontal=True, gap="small"):
            if res.get("domain"):
                if st.button(
                    t("assistant.recovery_all_areas", locale=locale),
                    key="assistant_recover_all_areas",
                    type="primary",
                    icon=material_icon("filter"),
                ):
                    st.session_state["portal_assistant_domain"] = ""
                    st.session_state["portal_assistant_autorun"] = True
                    st.rerun()
            if st.button(
                t("assistant.recovery_open_search", locale=locale),
                key="assistant_recover_search",
                icon=material_icon("search"),
            ):
                query = str(res.get("question") or "").strip()
                st.session_state["portal_search_query"] = query
                st.session_state["portal_pending_search_query"] = query
                st.session_state["portal_last_logged_search"] = None
                st.session_state["portal_tab"] = "search"
                sync_tab_to_query_params("search")
                st.rerun()
            if res.get("intent") != "access_help":
                if st.button(
                    t("assistant.recovery_access_help", locale=locale),
                    key="assistant_recover_access",
                    icon=material_icon("shield"),
                ):
                    st.session_state["portal_assistant_intent"] = "access_help"
                    st.session_state["portal_assistant_autorun"] = True
                    st.rerun()

"""In-place modal dialogs (``@st.dialog``) for Data Dictionary previews and Workspace/Dashboard Access Requests."""
from __future__ import annotations

import logging
from typing import Any

import streamlit as st
from platform_ui.components import render_editorial_table
from platform_ui.icons import material_icon

from src.auth import AuthenticatedUser
from src.db import create_access_request
from src.platform_auth import dictionary_access_token
from src.services.dd_client import get_table_detail
from src.services.table_api_client import (
    build_consumer_snippets,
    fetch_authorized_published_apis,
    get_table_api_base_url,
    request_api_publication,
    table_api_access_token,
)
from src.ui.i18n import format_domain, format_table_title, t
from src.ui.state import (
    log_ui_event,
    push_toast,
    record_recent_and_event,
    run_async,
    tracked_asset_url,
)


def _clear_table_dialog() -> None:
    st.session_state["portal_selected_table"] = None
    st.session_state["portal_last_logged_table"] = None


def _clear_access_dialog() -> None:
    st.session_state["portal_access_target"] = None


def _render_table_api_drawer(
    detail: dict[str, Any],
    *,
    locale: str,
    bearer_token: str | None = None,
) -> None:
    full_name = str(detail.get("full_name") or "")
    if not full_name:
        return
    base_url = get_table_api_base_url()
    published = fetch_authorized_published_apis(
        bearer_token=bearer_token,
        base_url=base_url,
        error_ttl_seconds=15.0,
    )
    summary = published.get(full_name)
    if summary is not None:
        snippets = build_consumer_snippets(summary, api_base_url=base_url)
        dep = str(summary.get("deprecation_status") or "active") == "deprecated"
        badge_key = "api_ux.deprecated_badge" if dep else "api_ux.available_badge"
        with st.expander(f"{t(badge_key, locale=locale)} · {snippets['capabilities']}", expanded=False):
            st.caption(t("api_ux.freshness_caption", locale=locale, freshness=str(summary.get("freshness_at") or "—")))
            st.caption(f"{t('api_ux.schema_label', locale=locale)}: `{snippets['schema_url']}`")
            st.code(snippets["curl"], language="bash")
            st.code(snippets["python"], language="python")
        return
    if not base_url or full_name.count(".") != 2:
        return
    cat, sch, tbl = full_name.split(".", 2)
    with st.expander(t("api_ux.request_btn", locale=locale), expanded=False):
        just = st.text_input(
            t("api_ux.request_justification", locale=locale),
            placeholder=t("api_ux.request_placeholder", locale=locale),
            key=f"portal_api_just_{full_name}",
        )
        if st.button(t("api_ux.request_submit", locale=locale), key=f"portal_api_sub_{full_name}", type="primary"):
            if len(just.strip()) < 5:
                st.warning(t("api_ux.request_too_short", locale=locale))
            else:
                cols = [str(c.get("column_name")) for c in (detail.get("columns") or []) if c.get("column_name")]
                ok, info = request_api_publication(
                    cat,
                    sch,
                    tbl,
                    just,
                    requested_columns=cols or None,
                    bearer_token=bearer_token,
                    base_url=base_url,
                )
                if ok:
                    st.success(t("api_ux.request_success", locale=locale, dataset_id=info))
                else:
                    st.error(t("api_ux.request_error", locale=locale, detail=info))


def render_table_detail_dialog(
    user: AuthenticatedUser,
    table_name: str,
    *,
    locale: str,
) -> None:
    """Open an in-place modal displaying a dataset's business definition and columns."""

    @st.dialog(
        t("dialog.table_eyebrow", locale=locale),
        width="large",
        icon=material_icon("book"),
        on_dismiss=_clear_table_dialog,
    )
    def _dialog() -> None:
        async def _load_detail():
            tok = await dictionary_access_token(user)
            return await get_table_detail(
                table_name,
                user.effective_groups,
                bearer_token=tok,
                is_simulating=user.is_simulating,
            )

        detail = run_async(_load_detail())
        if not detail:
            st.warning(t("dialog.table_not_accessible", locale=locale))
        else:
            if st.session_state.get("portal_last_logged_table") != table_name:
                record_recent_and_event(
                    user,
                    "dictionary_handoff",
                    asset_type="table",
                    asset_id=table_name,
                )
                st.session_state["portal_last_logged_table"] = table_name

            st.caption(format_table_title(detail["full_name"]))
            st.subheader(detail["full_name"], anchor=False)
            quality_score = detail.get("dq_score")
            quality_status = detail.get("dq_status")
            quality = (
                f"{quality_score} ({quality_status})"
                if quality_score and quality_status
                else str(quality_score or quality_status or "—")
            )
            st.caption(
                t(
                    "dialog.table_meta",
                    locale=locale,
                    domain=format_domain(detail.get("domain") or "—", locale=locale),
                    steward=detail.get("steward_email") or "—",
                    quality=quality,
                )
            )
            st.write(detail.get("description") or t("dialog.table_no_desc", locale=locale))

            columns = detail.get("columns") or []
            if columns:
                headers = [
                    t("dialog.col_field", locale=locale),
                    t("dialog.col_format", locale=locale),
                    t("dialog.col_definition", locale=locale),
                ]
                rows = [
                    [
                        {"text": str(col.get("column_name") or "—"), "mono": True},
                        {"text": str(col.get("data_type") or "—"), "mono": True},
                        str(col.get("description") or "—"),
                    ]
                    for col in columns
                ]
                render_editorial_table(
                    headers,
                    rows,
                    caption=t("dialog.table_caption", locale=locale, name=format_table_title(detail["full_name"])),
                )

            _render_table_api_drawer(detail, locale=locale, bearer_token=table_api_access_token(user))

            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                dd_link = tracked_asset_url(
                    "table",
                    detail["full_name"],
                    detail.get("dd_app_link"),
                    is_simulating=user.is_simulating,
                )
                if dd_link:
                    st.link_button(
                        t("dialog.open_dictionary", locale=locale),
                        dd_link,
                        type="primary",
                        icon=material_icon("external"),
                    )
                if st.button(
                    t("a11y.close_table_preview", locale=locale),
                    key="ws_close_table_detail",
                    icon=material_icon("x"),
                ):
                    _clear_table_dialog()
                    st.rerun()
            return

        if st.button(
            t("a11y.close_table_preview", locale=locale),
            key="ws_close_table_detail",
            icon=material_icon("x"),
        ):
            _clear_table_dialog()
            st.rerun()

    _dialog()


def render_access_request_dialog(
    user: AuthenticatedUser,
    target: dict[str, Any],
    *,
    locale: str,
) -> None:
    """Open an in-place modal to submit an access request for a restricted asset."""

    @st.dialog(
        t("dialog.access_eyebrow", locale=locale),
        width="medium",
        icon=material_icon("lock"),
        on_dismiss=_clear_access_dialog,
    )
    def _dialog() -> None:
        st.subheader(str(target.get("name") or ""), anchor=False)
        with st.form(key="portal_access_request_form", border=False):
            justification = st.text_area(
                t("dialog.access_justification_label", locale=locale),
                placeholder=t("dialog.access_placeholder", locale=locale),
                key="portal_access_justification",
            )
            c1, c2 = st.columns(2)
            submitted = c1.form_submit_button(
                t("dialog.submit_access", locale=locale),
                type="primary",
                icon=material_icon("check"),
                width="stretch",
            )
            cancelled = c2.form_submit_button(
                t("dialog.cancel", locale=locale),
                icon=material_icon("x"),
                width="stretch",
            )
            if cancelled:
                _clear_access_dialog()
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
                            asset_type=str(target["asset_type"]),
                            asset_id=str(target["asset_id"]),
                            justification=justification.strip(),
                            effective_groups=user.effective_groups,
                        )
                        log_ui_event(
                            user,
                            "access_request",
                            asset_type=str(target["asset_type"]),
                            asset_id=str(target["asset_id"]),
                        )
                        msg = t("dialog.access_submitted", locale=locale, name=target["name"])
                        st.session_state["portal_status_banner"] = msg
                        push_toast(msg, icon=material_icon("check"))
                        _clear_access_dialog()
                        st.rerun()
                    except ValueError as exc:
                        logging.getLogger(__name__).warning("Access request failed: %s", type(exc).__name__)
                        st.error(t("dialog.access_failed", locale=locale))

    _dialog()


def render_active_dialogs(user: AuthenticatedUser, *, locale: str) -> None:
    """Render whichever in-place modal dialog is currently requested in session state."""
    access_target = st.session_state.get("portal_access_target")
    selected_table = st.session_state.get("portal_selected_table")
    if isinstance(access_target, dict) and access_target.get("asset_id"):
        render_access_request_dialog(user, access_target, locale=locale)
    elif isinstance(selected_table, str) and selected_table:
        render_table_detail_dialog(user, selected_table, locale=locale)


__all__ = [
    "render_access_request_dialog",
    "render_active_dialogs",
    "render_table_detail_dialog",
]

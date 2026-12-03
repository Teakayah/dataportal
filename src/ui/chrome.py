"""Shared Streamlit chrome: ``platform_ui`` header/footer/theme, sign-in, and Admin Role Simulator bar."""
from __future__ import annotations

from html import escape
from typing import Any, Optional

import streamlit as st
from platform_ui.chrome import render_footer, render_header, render_signin_view

from src.auth import AuthenticatedUser, list_mock_personas
from src.config import get_dd_app_url, is_mock_auth_enabled
from src.db import list_all_known_groups
from src.services.demo_handoff import dictionary_handoff_url, get_handoff_secret
from src.ui.i18n import format_department, t
from src.ui.state import (
    get_locale,
    get_theme_preferences_for_user,
    set_locale,
    sign_out_current_user,
)


def render_portal_header(
    user: Optional[AuthenticatedUser],
    brand_profile: dict[str, Any],
) -> dict[str, Any]:
    """Render shared ``platform_ui`` editorial header preserving active state on toggles."""
    locale = get_locale()
    nav_tabs: list[tuple[str, str]] = []
    if user is not None:
        nav_tabs = [
            ("overview", t("nav.overview", locale=locale)),
            ("workspaces", t("nav.workspaces", locale=locale)),
            ("search", t("nav.search", locale=locale)),
            ("assistant", t("nav.assistant", locale=locale)),
        ]
        if user.is_admin or any(
            r in user.effective_roles
            for r in ("operations_viewer", "service_operator", "brand_administrator", "access_approver")
        ):
            nav_tabs.append(("admin", t("nav.admin", locale=locale)))

    active_tab = str(st.session_state.get("portal_tab", "overview"))
    prefs = get_theme_preferences_for_user(user)
    prev_theme = prefs.load() if prefs is not None else st.session_state.get("_platform_theme_mode", "system")

    def _on_tab(tab_id: str) -> None:
        st.session_state["portal_tab"] = tab_id

    def _on_locale(new_loc: str) -> None:
        set_locale(new_loc)

    def _on_sign_out() -> None:
        sign_out_current_user()

    company_name = brand_profile.get("company_name")
    app_title = t("app.title", locale=locale)
    if company_name and company_name != "Data Platform":
        app_title = f"{app_title} · {company_name}"
    companion_link = (
        (t("nav.dictionary", locale=locale),
         dictionary_handoff_url(is_simulating=user.is_simulating) or get_dd_app_url())
        if user is not None else None
    )
    res = render_header(
        app_title=app_title,
        brand_profile=brand_profile,
        nav_tabs=nav_tabs,
        companion_link=companion_link,
        active_tab=active_tab,
        on_tab_select=_on_tab,
        locale=locale,
        on_locale_change=_on_locale,
        theme_preferences=prefs,
        user_email=user.email if user else "",
        user_role=user.primary_admin_role if user and (user.is_admin or user.roles) else "",
        on_sign_out=_on_sign_out,
        inject_observer=True,
    )

    # Trigger immediate rerun on navigation, locale, theme, or sign-out click so CSS & body stay synced
    if res["signed_out"]:
        st.rerun()
    if res["locale"] != locale:
        set_locale(res["locale"])
        st.rerun()
    if res["theme_mode"] != (prev_theme or "system"):
        st.rerun()
    if user is not None and res["tab"] != active_tab:
        st.session_state["portal_tab"] = res["tab"]
        st.rerun()
    return res


def render_portal_signin(*, locale: str) -> None:
    """Render Entra ID sign-in and gated development mock persona cards."""
    intro, action = st.columns([6, 4], gap="large")
    with intro, st.container(key="platform_signin_intro"):
        st.title(t("auth.headline", locale=locale), anchor=False)
        st.write(t("auth.subcopy", locale=locale))
    with action, st.container(key="platform_signin_panel"):
        _render_portal_auth_controls(locale=locale)


def _render_portal_auth_controls(*, locale: str) -> None:
    if get_handoff_secret():
        st.subheader(t("auth.dev_personas", locale=locale), anchor=False)
        st.html(
            '<form class="portal-demo-signin" method="post" action="/api/v1/auth/demo-browser-login">'
            f'<input type="hidden" name="open_dictionary" value="{escape(st.query_params.get("open_dictionary", ""))}">'
            f'<input type="hidden" name="table" value="{escape(st.query_params.get("table", "")[:255])}">'
            + " ".join(
                f'<button type="submit" name="persona" value="{escape(persona.id)}">{escape(persona.name)}</button>'
                for persona in list_mock_personas()
            )
            + "</form>"
        )
        return

    personas_payload: list[dict[str, Any]] = []
    if is_mock_auth_enabled():
        for p in list_mock_personas():
            personas_payload.append({"id": p.id, "name": f"{p.label} — {p.name}"})

    def _on_persona(pid: str) -> None:
        st.session_state["portal_user_persona"] = pid
        st.session_state["portal_simulated_groups"] = None
        st.rerun()

    auth_url = "/api/v1/auth/login" if not is_mock_auth_enabled() else None
    if auth_url:
        st.subheader(t("auth.sign_in_eyebrow", locale=locale), anchor=False)
    render_signin_view(
        locale=locale,
        auth_url=auth_url,
        dev_personas=personas_payload,
        on_persona_signin=_on_persona,
        show_heading=False,
    )


def render_simulator_bar(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Admin Role Simulator bar strictly gated on ``user.is_admin``."""
    if not user.is_admin:
        return

    with st.expander(
        t("simulator.eyebrow", locale=locale).removeprefix("§ "),
        expanded=st.session_state.get("portal_simulated_groups") is not None,
    ):
        cols = st.columns([2, 4, 2])
        with cols[0]:
            st.write(t("simulator.prompt", locale=locale))
        all_groups = list_all_known_groups()
        preset_ids: list[str] = ["none", "all_employees", "finance_group", "research_group", "hr_group", "it_group"]
        preset_groups: dict[str, Optional[list[str]]] = {
            "none": None,
            "all_employees": ["SELECT_ALL_USERS", "all_employees"],
            "finance_group": ["finance_group", "all_employees", "SELECT_ALL_USERS"],
            "research_group": ["research_group", "all_employees", "SELECT_ALL_USERS"],
            "hr_group": ["hr_group", "all_employees", "SELECT_ALL_USERS"],
            "it_group": ["it_group", "all_employees", "SELECT_ALL_USERS"],
        }
        preset_labels: dict[str, str] = {
            "none": "—",
            "all_employees": t("simulator.all_employees", locale=locale),
            "finance_group": t("groups.finance_group", locale=locale),
            "research_group": t("groups.research_group", locale=locale),
            "hr_group": t("groups.hr_group", locale=locale),
            "it_group": t("groups.it_group", locale=locale),
        }
        for grp in all_groups:
            if grp not in ("finance_group", "research_group", "hr_group", "it_group", "all_employees", "SELECT_ALL_USERS"):
                preset_ids.append(grp)
                preset_groups[grp] = [grp, "SELECT_ALL_USERS"]
                preset_labels[grp] = grp

        current_sim = st.session_state.get("portal_simulated_groups")
        matched_id = "none"
        if current_sim is not None:
            for pid, grps in preset_groups.items():
                if grps == current_sim:
                    matched_id = pid
                    break
            else:
                custom_id = "__custom__"
                preset_ids.append(custom_id)
                preset_groups[custom_id] = current_sim
                preset_labels[custom_id] = ", ".join(current_sim)
                matched_id = custom_id

        with cols[1]:
            chosen_id = st.selectbox(
                t("a11y.role_preview", locale=locale),
                options=preset_ids,
                index=preset_ids.index(matched_id),
                format_func=lambda pid: preset_labels.get(pid, pid),
                key="portal_sim_select",
                label_visibility="collapsed",
            )
            if preset_groups[chosen_id] != current_sim:
                st.session_state["portal_simulated_groups"] = preset_groups[chosen_id]
                st.rerun()

        with cols[2]:
            if current_sim is not None:
                def _reset_sim() -> None:
                    st.session_state["portal_simulated_groups"] = None
                    st.session_state["portal_sim_select"] = "none"

                st.warning(t("simulator.previewing_role", locale=locale))
                st.button(
                    t("simulator.reset_view", locale=locale),
                    key="portal_sim_reset",
                    on_click=_reset_sim,
                )


def render_portal_footer(user: Optional[AuthenticatedUser], *, locale: str) -> None:
    """Render standardized bilingual footer with companion Data Dictionary link."""
    if user is not None:
        dept = format_department(user.department, locale=locale)
        extra = t("app.footer_home", locale=locale, department=dept)
    else:
        extra = t("app.footer_signin", locale=locale)
    render_footer(locale=locale, extra_text=extra)

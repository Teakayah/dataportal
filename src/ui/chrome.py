"""Shared Streamlit chrome: ``platform_ui`` header/footer/theme, sign-in, and Admin Role Simulator bar."""
from __future__ import annotations

from html import escape
from typing import Any, Optional

import streamlit as st
from platform_ui.chrome import (
    MS_LOGO_SVG,
    append_theme_query_param,
    render_footer,
    render_header,
    render_signin_hero,
    render_signin_view,
)
from platform_ui.theme import get_theme_mode
from platform_ui.components import (
    render_eyebrow,
    render_notice_strip,
    render_pillar_header_html,
    render_section_header,
)
from platform_ui.icons import inline_icon_svg, material_icon

from src.auth import AuthenticatedUser, list_mock_personas
from src.config import get_dd_app_url, is_mock_auth_enabled
from src.db import list_all_known_groups
from src.services.demo_handoff import dictionary_handoff_url, get_handoff_secret
from src.ui.i18n import format_department, format_group_name, t
from src.ui.state import (
    get_locale,
    get_theme_preferences_for_user,
    set_locale,
    sign_out_current_user,
    sync_tab_to_query_params,
    tracked_asset_url,
)

_NAV_ICONS = {
    "overview": "home",
    "workspaces": "dashboard",
    "search": "search",
    "assistant": "compass",
    "admin": "shield",
}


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
            for r in ("operations_viewer", "service_operator", "access_approver")
        ):
            nav_tabs.append(("admin", t("nav.admin", locale=locale)))

    active_tab = str(st.session_state.get("portal_tab", "overview"))
    prefs = get_theme_preferences_for_user(user)
    prev_theme = get_theme_mode(brand_profile.get("default_theme_mode", "system"), preferences=prefs)

    def _on_tab(tab_id: str) -> None:
        st.session_state["portal_tab"] = tab_id
        sync_tab_to_query_params(tab_id)

    def _on_locale(new_loc: str) -> None:
        set_locale(new_loc)

    def _on_sign_out() -> None:
        sign_out_current_user()

    def _on_brand_home() -> None:
        st.session_state["portal_tab"] = "overview"
        sync_tab_to_query_params("overview")

    company_name = brand_profile.get("company_name")
    base_title = t("app.title", locale=locale)
    app_title = str(company_name) if company_name and company_name != "Data Platform" else base_title

    raw_dd_url = (
        (dictionary_handoff_url(is_simulating=user.is_simulating) or get_dd_app_url())
        if user is not None
        else None
    )
    raw_dd_url = append_theme_query_param(raw_dd_url, prev_theme)
    tracked_dd = (
        tracked_asset_url(
            "app",
            "datadictionary",
            raw_dd_url,
            is_simulating=user.is_simulating,
        )
        if user is not None and raw_dd_url
        else None
    )
    companion_link = (t("nav.dictionary", locale=locale), tracked_dd) if tracked_dd else None

    if user is None:
        page_title = f"{app_title} — Power BI & {t('app.companion', locale=locale)}"
    else:
        nav_label = t(f"nav.{active_tab}", locale=locale) if active_tab in ("overview", "workspaces", "search", "assistant", "admin") else app_title
        page_title = f"{nav_label} — {app_title}"

    res = render_header(
        app_title=app_title,
        brand_profile=brand_profile,
        brand_badge=t("app.badge", locale=locale) if user is None else "",
        nav_tabs=nav_tabs,
        nav_icons=_NAV_ICONS,
        show_nav_indices=True,
        companion_link=companion_link,
        companion_before_admin=True,
        active_tab=active_tab,
        on_tab_select=_on_tab,
        on_brand_click=_on_brand_home if user is not None else None,
        locale=locale,
        on_locale_change=_on_locale,
        theme_mode=prev_theme,
        theme_preferences=prefs,
        user_email=user.email if user else "",
        user_role=user.primary_admin_role if user and (user.is_admin or user.roles) else "",
        user_name=user.name if user else "",
        user_department=format_department(user.department, locale=locale) if user else "",
        on_sign_out=_on_sign_out,
        page_title=page_title,
        inject_observer=True,
    )

    if res["signed_out"]:
        st.rerun()
    if res["locale"] != locale:
        set_locale(res["locale"])
        st.rerun()
    if res["theme_mode"] != prev_theme:
        st.rerun()
    if user is not None and res["tab"] != active_tab:
        st.session_state["portal_tab"] = res["tab"]
        sync_tab_to_query_params(res["tab"])
        st.rerun()
    return res


def render_portal_signin(
    brand_profile: dict[str, Any] | None = None,
    *,
    locale: str,
) -> None:
    """Render Entra ID sign-in, editorial hero, badges, 3-pillar guide, and gated dev personas."""
    brand_title = (
        str(brand_profile.get("company_name"))
        if brand_profile and brand_profile.get("company_name") not in (None, "", "Data Platform")
        else t("app.title", locale=locale)
    )

    intro, action = st.columns([6, 4], gap="large")
    with intro:
        render_signin_hero(
            brand_profile,
            title=brand_title,
            eyebrow=t("auth.eyebrow", locale=locale),
            headline=t("auth.headline", locale=locale),
            subcopy=t("auth.subcopy", locale=locale),
            badges=[
                {"label": t("auth.badge_dashboards", locale=locale), "variant": "granted", "icon": "barChart"},
                {"label": t("auth.badge_dictionary", locale=locale), "variant": "info", "icon": "book"},
                {"label": t("auth.badge_discovery", locale=locale), "variant": "accent", "icon": "compass"},
            ],
            locale=locale,
        )

    with action, st.container(key="platform_signin_panel"):
        _render_portal_auth_controls(locale=locale)

    st.write("")
    render_section_header(
        t("pillar.section_title", locale=locale),
        eyebrow=t("pillar.section_eyebrow", locale=locale),
        level=2,
    )
    p1, p2, p3 = st.columns(3, gap="medium")
    for col, idx in zip((p1, p2, p3), (1, 2, 3), strict=True):
        with col, st.container(key=f"portal_pillar_signin_{idx}"):
            st.html(
                render_pillar_header_html(
                    t(f"auth.pillar_label_{idx}", locale=locale),
                    t(f"pillar.{idx}.title", locale=locale),
                    t(f"pillar.{idx}.desc", locale=locale),
                )
            )


def _render_portal_auth_controls(*, locale: str) -> None:
    render_eyebrow(t("auth.sign_in_eyebrow", locale=locale))
    st.subheader(t("auth.sign_in_entra", locale=locale), anchor=False)

    if get_handoff_secret():
        open_dict = escape(st.query_params.get("open_dictionary", ""), quote=True)
        table_qp = escape(st.query_params.get("table", "")[:255], quote=True)
        arrow_svg = inline_icon_svg("arrow", size=14)
        persona_buttons = "".join(
            f'<button type="submit" name="persona" value="{escape(persona.id, quote=True)}">'
            f'<span><span class="portal-persona-title">{escape(persona.name)} · '
            f'{escape(format_department(persona.label, locale=locale))}</span>'
            f'<span class="portal-persona-meta">{escape(format_department(persona.department, locale=locale))}'
            f' — {escape(persona.description)}</span></span>'
            f"{arrow_svg}</button>"
            for persona in list_mock_personas()
        )
        st.html(
            '<form class="portal-demo-signin" method="post" action="/api/v1/auth/demo-browser-login">'
            f'<input type="hidden" name="open_dictionary" value="{open_dict}">'
            f'<input type="hidden" name="table" value="{table_qp}">'
            f'<button type="submit" name="persona" value="admin" class="portal-demo-sso">'
            f"{MS_LOGO_SVG}<span>{escape(t('auth.sign_in_entra', locale=locale))}</span></button>"
            f'<div class="platform-eyebrow" style="margin:.25rem 0;">{escape(t("auth.dev_personas", locale=locale))}</div>'
            f"{persona_buttons}"
            "</form>"
        )
        return

    personas_payload: list[dict[str, Any]] = []
    mock_enabled = is_mock_auth_enabled()
    if mock_enabled:
        for p in list_mock_personas():
            personas_payload.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "label": format_department(p.label, locale=locale),
                    "department": format_department(p.department, locale=locale),
                    "description": p.description,
                }
            )

    def _on_persona(pid: str) -> None:
        st.session_state["portal_user_persona"] = pid
        st.session_state["portal_simulated_groups"] = None
        st.rerun()

    render_signin_view(
        locale=locale,
        auth_url="/api/v1/auth/login" if not mock_enabled else None,
        on_entra_signin=(lambda: _on_persona("admin")) if mock_enabled else None,
        dev_personas=personas_payload,
        on_persona_signin=_on_persona,
        show_heading=False,
        entra_label=t("auth.sign_in_entra", locale=locale),
        dev_personas_label=t("auth.dev_personas", locale=locale),
    )


def render_simulator_bar(user: AuthenticatedUser, *, locale: str) -> None:
    """Render Admin Role Simulator bar strictly gated on ``user.is_admin``."""
    if not user.is_admin:
        return

    current_sim: Optional[list[str]] = st.session_state.get("portal_simulated_groups")
    all_groups = list_all_known_groups()

    with st.expander(
        t("simulator.eyebrow", locale=locale).removeprefix("§ "),
        expanded=current_sim is not None,
    ):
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
                preset_labels[grp] = format_group_name(grp, locale=locale)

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
                preset_labels[custom_id] = ", ".join(format_group_name(g, locale=locale) for g in current_sim)
                matched_id = custom_id

        def _apply_sim_groups(groups: Optional[list[str]]) -> None:
            st.session_state["portal_simulated_groups"] = groups
            if groups is None:
                st.session_state["portal_sim_select"] = "none"
                return
            for pid, grps in preset_groups.items():
                if grps == groups:
                    st.session_state["portal_sim_select"] = pid
                    return
            st.session_state["portal_sim_select"] = "__custom__"

        if current_sim is not None:
            sim_names = ", ".join(format_group_name(g, locale=locale) for g in current_sim)
            render_notice_strip(
                sim_names,
                title=t("simulator.previewing_role", locale=locale),
                badge=t("simulator.eyebrow", locale=locale),
                badge_variant="accent",
                icon="user",
            )

        with st.container(key="portal_sim_presets", horizontal=True, vertical_alignment="center", gap="small"):
            st.caption(t("simulator.prompt", locale=locale), width="content")
            for pid in ("finance_group", "research_group", "hr_group", "it_group", "all_employees"):
                is_active_preset = current_sim is not None and preset_groups[pid] == current_sim
                st.button(
                    preset_labels[pid],
                    key=f"sim_preset_btn_{pid}",
                    type="primary" if is_active_preset else "secondary",
                    on_click=_apply_sim_groups,
                    args=(list(preset_groups[pid] or ()),),
                )

        cols = st.columns([4, 2], vertical_alignment="center")
        with cols[0]:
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

        with cols[1]:
            if current_sim is not None:
                st.button(
                    t("simulator.reset_view", locale=locale),
                    key="portal_sim_reset",
                    icon=material_icon("refresh"),
                    on_click=_apply_sim_groups,
                    args=(None,),
                )

        # Individual Entra group toggle pills for multi-group role simulation parity
        toggleable = [g for g in all_groups if g != "SELECT_ALL_USERS"]
        if toggleable:
            active_set = set(current_sim or [])
            with st.container(key="portal_sim_group_pills", horizontal=True, gap="small"):
                for grp in toggleable:
                    selected = grp in active_set
                    updated = set(active_set)
                    if selected:
                        updated.discard(grp)
                    else:
                        updated.add(grp)
                    next_groups = sorted(updated) if updated else None
                    st.button(
                        format_group_name(grp, locale=locale),
                        key=f"sim_grp_pill_{grp}",
                        type="primary" if selected else "secondary",
                        icon=material_icon("check") if selected else material_icon("user"),
                        on_click=_apply_sim_groups,
                        args=(next_groups,),
                    )


def render_portal_footer(user: Optional[AuthenticatedUser], *, locale: str) -> None:
    """Render standardized bilingual footer with companion Business Data Dictionary link."""
    if user is not None:
        dept = format_department(user.department, locale=locale)
        extra = t("app.footer_home", locale=locale, department=dept)
        raw_url = dictionary_handoff_url(is_simulating=user.is_simulating) or get_dd_app_url()
        dd_url = tracked_asset_url(
            "app",
            "datadictionary",
            raw_url,
            is_simulating=user.is_simulating,
        ) or raw_url
    else:
        extra = t("app.footer_signin", locale=locale)
        dd_url = ""
    render_footer(
        locale=locale,
        extra_text=extra,
        companion_label=t("app.footer_companion", locale=locale),
        companion_name=t("app.companion", locale=locale),
        companion_url=dd_url,
    )

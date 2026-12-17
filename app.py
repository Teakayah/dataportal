"""Data Portal Streamlit entrypoint powered by ``platform_ui`` and ``platform_core``."""
from __future__ import annotations

from pathlib import Path

import streamlit as st
from platform_ui.components import render_notice_strip
from platform_ui.icons import get_favicon_data_uri
from platform_ui.state import hydrate_query_params
from platform_ui.theme import build_theme_css, get_cached_brand_client, get_theme_mode, inject_theme_css

from src.config import get_portal_api_url
from src.services.branding import get_cached_public_brand_profile
from src.ui.admin import render_admin
from src.ui.assistant import render_assistant
from src.ui.chrome import (
    render_portal_footer,
    render_portal_header,
    render_portal_signin,
    render_simulator_bar,
)
from src.ui.dialogs import render_active_dialogs
from src.ui.overview import render_overview
from src.ui.search import render_search
from src.ui.state import (
    VALID_TABS,
    flush_toast,
    get_active_user,
    get_locale,
    get_theme_preferences_for_user,
    init_portal_state,
)
from src.ui.workspaces import render_workspaces


def _load_active_brand() -> dict:
    api_url = get_portal_api_url()
    if api_url:
        try:
            return get_cached_brand_client(api_url, ttl_seconds=30.0).get_active_profile()
        except Exception:
            pass
    return get_cached_public_brand_profile()


def prepare_ui() -> None:
    """Prime public appearance assets without rendering a Streamlit session."""
    get_favicon_data_uri()
    profile = _load_active_brand()
    build_theme_css(profile, theme_mode=profile.get("default_theme_mode", "light"))


def _hydrate_tab_from_query_params() -> None:
    """Honor initial ``?tab=<tab>`` and ``?q=<query>`` deep links once per session."""
    hydrate_query_params(
        {
            "tab": {"state_keys": ("portal_tab",), "allowed": VALID_TABS, "lower": True},
            "q": {"state_keys": ("portal_search_query", "portal_pending_search_query")},
        },
        guard_key="_portal_qp_hydrated",
    )


def main() -> None:
    """Render the Data Portal Streamlit application."""
    st.set_page_config(
        page_title="Data Portal",
        page_icon=get_favicon_data_uri(),
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    init_portal_state()
    _hydrate_tab_from_query_params()

    user = get_active_user()
    locale = get_locale()
    brand_profile = _load_active_brand()
    prefs = get_theme_preferences_for_user(user)
    theme_mode = get_theme_mode(brand_profile.get("default_theme_mode", "light"), preferences=prefs)
    inject_theme_css(
        brand_profile,
        theme_mode=theme_mode,
        theme_preferences=prefs,
        app_stylesheet=Path(__file__).parent / "src" / "ui" / "editorial.css",
    )

    render_portal_header(user, brand_profile, theme_mode=theme_mode)

    if user is None:
        render_portal_signin(brand_profile=brand_profile, locale=locale)
        render_portal_footer(None, locale=locale, brand_profile=brand_profile)
        flush_toast()
        return

    render_simulator_bar(user, locale=locale)
    banner_msg = st.session_state.pop("portal_status_banner", None)
    if banner_msg:
        render_notice_strip(str(banner_msg), icon="check")
    render_active_dialogs(user, locale=locale)

    tab = str(st.session_state.get("portal_tab", "overview"))
    if tab == "overview":
        render_overview(user, locale=locale)
    elif tab == "workspaces":
        render_workspaces(user, locale=locale)
    elif tab == "search":
        render_search(user, locale=locale)
    elif tab == "assistant":
        render_assistant(user, locale=locale)
    elif tab == "admin":
        render_admin(user, locale=locale)
    else:
        render_overview(user, locale=locale)

    render_portal_footer(user, locale=locale, brand_profile=brand_profile)
    flush_toast()


if __name__ == "__main__":
    main()

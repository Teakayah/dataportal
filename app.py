"""Data Portal Streamlit entrypoint powered by ``platform_ui`` and ``platform_core``."""
from __future__ import annotations

from pathlib import Path

import streamlit as st
from platform_ui.theme import BrandProfileClient, inject_theme_css

from src.config import get_portal_api_url
from src.services.branding import get_active_brand_profile
from src.ui.admin import render_admin
from src.ui.assistant import render_assistant
from src.ui.chrome import (
    render_portal_footer,
    render_portal_header,
    render_portal_signin,
    render_simulator_bar,
)
from src.ui.overview import render_overview
from src.ui.search import render_search
from src.ui.state import (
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
            return BrandProfileClient(api_url, ttl_seconds=30.0).get_active_profile()
        except Exception:
            pass
    return get_active_brand_profile()


def main() -> None:
    """Render the Data Portal Streamlit application."""
    st.set_page_config(
        page_title="Data Portal",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    init_portal_state()

    user = get_active_user()
    locale = get_locale()
    brand_profile = _load_active_brand()
    prefs = get_theme_preferences_for_user(user)
    inject_theme_css(brand_profile, theme_preferences=prefs)
    st.html(Path(__file__).parent / "src" / "ui" / "editorial.css")

    render_portal_header(user, brand_profile)

    if user is None:
        render_portal_signin(locale=locale)
        render_portal_footer(None, locale=locale)
        return

    render_simulator_bar(user, locale=locale)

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

    render_portal_footer(user, locale=locale)


if __name__ == "__main__":
    main()

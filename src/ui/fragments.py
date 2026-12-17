"""Revalidate Portal page context before processing fragment interactions."""
from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from src.auth import AuthenticatedUser
from src.ui.state import flush_toast, get_active_user, get_locale

Refresh = Callable[[], None]


def render_guarded_fragment(
    render: Callable[[AuthenticatedUser, str, Refresh], None],
    user: AuthenticatedUser,
    *,
    locale: str,
) -> None:
    """Run a page fragment only while its resolved session and access still match."""
    tab = st.session_state.get("portal_tab")
    groups = tuple(user.effective_groups)
    roles = tuple(user.effective_roles)
    first_render = True

    @st.fragment
    def page_fragment() -> None:
        nonlocal first_render
        full_run = first_render
        first_render = False
        # The app has already resolved the session for this fragment's first render.
        current_user = user if full_run else get_active_user()
        if (
            current_user is None
            or current_user != user
            or tuple(current_user.effective_groups) != groups
            or tuple(current_user.effective_roles) != roles
            or st.session_state.get("portal_tab") != tab
            or get_locale() != locale
        ):
            st.rerun()
            return

        def refresh() -> None:
            st.rerun(scope="app" if full_run else "fragment")

        render(current_user, locale, refresh)
        if not full_run:
            flush_toast()

    page_fragment()

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.auth import AuthenticatedUser
from src.ui import admin, fragments, overview, search, workspaces


@pytest.mark.parametrize(
    ("module", "page"),
    [(search, "search"), (workspaces, "workspaces"), (overview, "overview"), (admin, "admin")],
)
def test_portal_fragment_checks_context_before_rendering(monkeypatch, module, page):
    callbacks = []
    user = AuthenticatedUser(
        "employee", "fin@example.com", "Finance", "Finance", groups=["finance"], roles=["access_approver"],
    )

    def fragment(callback):
        callbacks.append(callback)
        return callback

    st = SimpleNamespace(fragment=fragment, session_state={"portal_tab": page}, rerun=Mock())
    monkeypatch.setattr(fragments, "st", st)
    active_locale = Mock(return_value="en")
    monkeypatch.setattr(fragments, "get_locale", active_locale)
    monkeypatch.setattr(fragments, "flush_toast", Mock())
    render = Mock(side_effect=lambda user, locale, refresh: refresh())
    monkeypatch.setattr(module, f"_render_{page}", render)
    active_user = Mock(return_value=user)
    monkeypatch.setattr(fragments, "get_active_user", active_user)

    getattr(module, f"render_{page}")(user, locale="en")
    active_user.assert_not_called()
    st.rerun.assert_called_once_with(scope="app")
    st.rerun.reset_mock()

    callbacks[0]()
    assert render.call_count == 2
    assert render.call_args.args[:2] == (user, "en")
    st.rerun.assert_called_once_with(scope="fragment")
    st.rerun.reset_mock()

    for changed_user in (replace(user, groups=["research"]), replace(user, roles=[]), None):
        active_user.return_value = changed_user
        callbacks[0]()

    active_user.return_value = user
    st.session_state["portal_tab"] = "assistant"
    callbacks[0]()
    st.session_state["portal_tab"] = page
    active_locale.return_value = "fr"
    callbacks[0]()

    assert st.rerun.call_count == 5
    assert all(not call.args and not call.kwargs for call in st.rerun.call_args_list)
    assert render.call_count == 2

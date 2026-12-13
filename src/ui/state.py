"""Streamlit session state, async bridge, auth user resolution, and theme preferences."""
from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urlencode

import streamlit as st
from platform_core.auth import safe_external_href
from platform_core.preferences import ThemePreferences
from platform_ui.chrome import append_theme_query_param
from platform_ui.state import (
    ResilientThemePreferences,
    flush_toast as _platform_flush_toast,
    push_toast as _platform_push_toast,
    run_async,
    sync_query_param,
)
from platform_ui.theme import get_theme_mode as _platform_get_theme_mode
from platform_ui.tokens import ALLOWED_THEME_MODES

from src.auth import AuthenticatedUser, _infer_department, get_mock_personas
from src.config import get_admin_groups, get_tenant_id, platform_auth_enabled
from src.db import get_legacy_user_theme_mode, get_runtime, shared_theme_preferences, upsert_preference
from src.platform_auth import browser_auth
from src.services.analytics import record_event
from src.services import demo_handoff
from src.ui.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES

DEFAULT_TAB = "overview"
VALID_TABS = ("overview", "workspaces", "search", "assistant", "admin")


class PortalThemePreferences(ResilientThemePreferences):
    """Resilient wrapper around ``platform_core.preferences.ThemePreferenceStore``."""

    def __init__(self, principal_id: str) -> None:
        super().__init__(get_runtime, principal_id=principal_id)

    def load(self) -> str | None:
        return super().load() or get_legacy_user_theme_mode(self.principal_id.partition(":")[2])


def init_portal_state() -> None:
    """Initialize stable session-state defaults without overwriting existing user selections."""
    defaults: dict[str, Any] = {
        "portal_locale": DEFAULT_LOCALE,
        "portal_tab": DEFAULT_TAB,
        "portal_admin_subtab": "insights",
        "portal_user_persona": None,
        "portal_entra_user": None,
        "portal_simulated_groups": None,
        "portal_simulator_open": False,
        "portal_include_discoverable": False,
        "portal_workspace_filter": None,
        "portal_domain_filter": "all",
        "portal_search_query": "",
        "portal_search_scope": "all",
        "portal_last_logged_search": None,
        "portal_last_logged_table": None,
        "portal_assistant_intent": "kpi_dashboard",
        "portal_assistant_domain": "",
        "portal_assistant_question": "",
        "portal_assistant_result": None,
        "portal_selected_table": None,
        "portal_access_target": None,
        "portal_status_banner": None,
        "portal_catalog_prefill_title": "",
        "portal_toast": None,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def get_locale() -> str:
    loc = str(st.session_state.get("portal_locale", DEFAULT_LOCALE)).strip().lower()
    return loc if loc in SUPPORTED_LOCALES else DEFAULT_LOCALE


def set_locale(locale: str) -> str:
    loc = locale if locale in SUPPORTED_LOCALES else DEFAULT_LOCALE
    st.session_state["portal_locale"] = loc
    return loc


def build_user_from_persona(persona_id: str) -> Optional[AuthenticatedUser]:
    """Construct an ``AuthenticatedUser`` for a development mock persona ID."""
    personas = get_mock_personas()
    spec = personas.get(persona_id)
    if not spec:
        return None
    groups = list(spec.get("groups") or [])
    roles = ["admin"] if not get_admin_groups().isdisjoint(groups) else []
    return AuthenticatedUser(
        oid=f"mock-oid-{spec['id']}",
        email=str(spec["email"]),
        name=str(spec["name"]),
        department=str(spec.get("department") or _infer_department(groups)),
        groups=groups,
        roles=roles,
        simulated_groups=st.session_state.get("portal_simulated_groups"),
        raw_token=f"mock-{persona_id}",
    )


def get_active_user() -> Optional[AuthenticatedUser]:
    """Return the signed-in ``AuthenticatedUser`` (or ``None`` if signed out)."""
    if demo_handoff.get_handoff_secret():
        sid = st.context.cookies.get("dd_portal_session", "")
        persona = demo_handoff.session_persona(sid) if sid.startswith(demo_handoff.SESSION_PREFIX) else None
        return build_user_from_persona(persona) if persona else None

    entra_dict = st.session_state.get("portal_entra_user")
    if isinstance(entra_dict, dict) and entra_dict.get("oid"):
        groups = list(entra_dict.get("groups") or [])
        user = AuthenticatedUser(
            oid=str(entra_dict["oid"]),
            email=str(entra_dict.get("email") or ""),
            name=str(entra_dict.get("name") or ""),
            department=str(entra_dict.get("department") or _infer_department(groups)),
            groups=groups,
            roles=list(entra_dict.get("roles") or []),
            simulated_groups=st.session_state.get("portal_simulated_groups"),
            browser_session_id=entra_dict.get("session_id"),
        )
        return user

    persona_id = st.session_state.get("portal_user_persona")
    if isinstance(persona_id, str) and persona_id:
        return build_user_from_persona(persona_id)

    # Check if BrowserAuth cookie session is present in Streamlit context
    b_auth = browser_auth()
    if b_auth is not None:
        try:
            cookies = getattr(st.context, "cookies", {}) or {}
            sid = cookies.get(b_auth.session_cookie, "")
            if sid:
                rec = b_auth.manager.get_session(sid)
                if rec:
                    groups = run_async(b_auth.groups(rec))
                    user = AuthenticatedUser(
                        oid=str(rec["oid"]),
                        email=str(rec.get("email") or ""),
                        name=str(rec.get("name") or ""),
                        department=_infer_department(groups),
                        groups=groups,
                        roles=list(rec.get("roles") or []),
                        simulated_groups=st.session_state.get("portal_simulated_groups"),
                        browser_session_id=str(rec["session_id"]),
                    )
                    return user
        except Exception:
            pass
    return None


def sign_out_current_user() -> None:
    """Clear current user & simulation state and revoke any active ``BrowserAuth`` Redis session."""
    if demo_handoff.get_handoff_secret():
        sid = st.context.cookies.get("dd_portal_session", "")
        if sid.startswith(demo_handoff.SESSION_PREFIX):
            demo_handoff.revoke_session(sid)
    b_auth = browser_auth()
    if b_auth is not None:
        sid = ""
        try:
            cookies = getattr(st.context, "cookies", {}) or {}
            sid = str(cookies.get(b_auth.session_cookie, "") or "")
        except Exception:
            sid = ""
        if not sid:
            entra_dict = st.session_state.get("portal_entra_user")
            if isinstance(entra_dict, dict):
                sid = str(entra_dict.get("session_id") or "")
        if sid:
            try:
                b_auth.manager.delete_session(sid)
            except Exception:
                pass
    st.session_state["portal_user_persona"] = None
    st.session_state["portal_entra_user"] = None
    st.session_state["portal_simulated_groups"] = None
    st.session_state["portal_simulator_open"] = False
    st.session_state["portal_sim_select"] = "none"
    st.session_state["portal_selected_table"] = None
    st.session_state["portal_access_target"] = None
    st.session_state["portal_tab"] = DEFAULT_TAB


def sync_tab_to_query_params(tab: str) -> None:
    """Update ``st.query_params['tab']`` cleanly on explicit user navigation."""
    sync_query_param("tab", tab, allowed=VALID_TABS)


def push_toast(message: str, *, icon: str | None = None) -> None:
    """Queue a transient toast notification for display at the end of the render cycle."""
    _platform_push_toast(message, icon=icon, key="portal_toast")


def flush_toast() -> None:
    """Display and clear any pending toast notification cleanly."""
    _platform_flush_toast(key="portal_toast")


def tracked_asset_url(
    asset_type: str,
    asset_id: str,
    fallback_url: str | None,
    *,
    is_simulating: bool = False,
) -> str | None:
    """Return a verified external URL, routing through ``/api/v1/portal/go`` when FastAPI session cookies are active."""
    safe_fallback = safe_external_href(fallback_url)
    if not safe_fallback:
        return None
    active_theme = _platform_get_theme_mode() if asset_type in ("app", "table") else None
    if not is_simulating and (demo_handoff.get_handoff_secret() or platform_auth_enabled()):
        params: dict[str, str] = {"asset_type": asset_type, "asset_id": asset_id}
        if active_theme in ALLOWED_THEME_MODES:
            params["theme"] = active_theme
        return f"/api/v1/portal/go?{urlencode(params)}"
    if active_theme in ALLOWED_THEME_MODES:
        return append_theme_query_param(safe_fallback, active_theme)
    return safe_fallback


def record_recent_and_event(
    user: AuthenticatedUser,
    event_type: str,
    *,
    asset_type: Optional[str] = None,
    asset_id: Optional[str] = None,
) -> Optional[str]:
    """Record a telemetry event and update personal recents unless admin simulation is active."""
    event_id = log_ui_event(
        user,
        event_type,
        asset_type=asset_type,
        asset_id=asset_id,
    )
    if (
        not user.is_simulating
        and event_type in ("dashboard_open", "workspace_open", "dictionary_handoff")
        and asset_type in ("workspace", "dashboard", "table")
        and asset_id
    ):
        upsert_preference(user.oid, asset_type, asset_id, "recent")
    return event_id


def get_theme_preferences_for_user(user: Optional[AuthenticatedUser]) -> ThemePreferences | None:
    """Return a durable ``PortalThemePreferences`` store when a user is signed in."""
    if user is None:
        return None
    tenant = get_tenant_id() or "default"
    return shared_theme_preferences(user.oid, fallback=PortalThemePreferences(f"{tenant}:{user.oid}"))


def log_ui_event(
    user: AuthenticatedUser,
    event_type: str,
    *,
    asset_type: Optional[str] = None,
    asset_id: Optional[str] = None,
    query_text: Optional[str] = None,
    results_count: Optional[int] = None,
) -> Optional[str]:
    """Record a telemetry event unless admin group simulation is active."""
    if user.is_simulating:
        return None
    return record_event(
        user_oid=user.oid,
        user_email=user.email,
        department=user.department,
        user_groups=user.effective_groups,
        event_type=event_type,
        asset_type=asset_type,
        asset_id=asset_id,
        query_text=query_text,
        results_count=results_count,
    )

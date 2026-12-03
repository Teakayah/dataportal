"""Streamlit session state, async bridge, auth user resolution, and theme preferences."""
from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Any, Coroutine, Optional, TypeVar

import streamlit as st
from platform_core.outbox import SnapshotOutOfDate
from platform_core.preferences import ThemePreferenceStore

from src.auth import AuthenticatedUser, _infer_department, get_mock_personas
from src.config import get_admin_groups, get_tenant_id
from src.db import get_runtime
from src.platform_auth import browser_auth
from src.services.analytics import record_event
from src.services import demo_handoff
from src.ui.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES

_T = TypeVar("_T")

DEFAULT_TAB = "overview"
VALID_TABS = ("overview", "workspaces", "search", "assistant", "admin")


class PortalThemePreferences:
    """Resilient wrapper around ``platform_core.preferences.ThemePreferenceStore``."""

    def __init__(self, principal_id: str) -> None:
        self.principal_id = principal_id

    def _store(self) -> ThemePreferenceStore:
        rt = get_runtime()
        return ThemePreferenceStore(rt.outbox, rt.ro_db, principal_id=self.principal_id)

    def load(self) -> str | None:
        rt = get_runtime()
        for _ in range(2):
            try:
                return self._store().load()
            except SnapshotOutOfDate:
                if rt.snapshot_path.exists():
                    rt.ro_db.swap_snapshot(rt.snapshot_path)
        return None

    def save(self, mode: str) -> None:
        self._store().save(mode)


def run_async(coro: Coroutine[Any, Any, _T]) -> _T:
    """Execute an async service coroutine cleanly inside Streamlit's synchronous script runner."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def init_portal_state() -> None:
    """Initialize stable session-state defaults without overwriting existing user selections."""
    defaults: dict[str, Any] = {
        "portal_locale": DEFAULT_LOCALE,
        "portal_tab": DEFAULT_TAB,
        "portal_admin_subtab": "insights",
        "portal_user_persona": None,
        "portal_entra_user": None,
        "portal_simulated_groups": None,
        "portal_include_discoverable": False,
        "portal_workspace_filter": None,
        "portal_domain_filter": "all",
        "portal_search_query": "",
        "portal_search_scope": "all",
        "portal_assistant_intent": "kpi_dashboard",
        "portal_assistant_domain": "",
        "portal_assistant_question": "",
        "portal_assistant_result": None,
        "portal_selected_table": None,
        "portal_access_target": None,
        "portal_brand_preview": None,
        "portal_status_banner": None,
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
    st.session_state["portal_sim_select"] = "none"
    st.session_state["portal_tab"] = DEFAULT_TAB


def get_theme_preferences_for_user(user: Optional[AuthenticatedUser]) -> Optional[PortalThemePreferences]:
    """Return a durable ``PortalThemePreferences`` store when a user is signed in."""
    if user is None:
        return None
    tenant = get_tenant_id() or "default"
    return PortalThemePreferences(f"{tenant}:{user.oid}")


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

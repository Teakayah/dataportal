"""Short-lived, single-use sign-in codes for the joint development demo."""

import hmac
import os
from pathlib import Path
import secrets
import time
from threading import Lock
from urllib.parse import urlencode

from src.config import get_dd_app_url, is_mock_auth_enabled, platform_auth_enabled

HANDOFF_PATH = "/api/v1/auth/demo-handoff"
SESSION_PREFIX = "demo-session-"
SESSION_TTL = 3600
_LIFETIME = 60
_MAX_PENDING = 1024
_pending: dict[str, tuple[float, str, str, str]] = {}
_sessions: dict[str, tuple[float, str]] = {}
_lock = Lock()


def get_handoff_secret() -> str:
    if not is_mock_auth_enabled():
        return ""
    secret = os.getenv("DD_DEMO_HANDOFF_SECRET", "").strip()
    path = os.getenv("DD_DEMO_HANDOFF_SECRET_FILE", "").strip()
    if not secret and path:
        try:
            secret = Path(path).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return secret if len(secret) >= 32 and secret.isascii() else ""


def dictionary_handoff_url(*, is_simulating: bool = False) -> str | None:
    if platform_auth_enabled():
        return f"{get_dd_app_url()}/api/v1/auth/login"
    return HANDOFF_PATH if get_handoff_secret() and not is_simulating else None


def dictionary_table_link(table: str, *, is_simulating: bool = False) -> str:
    target = dictionary_handoff_url(is_simulating=is_simulating) or f"{get_dd_app_url()}/"
    return f"{target}?{urlencode({'table': table})}"


def trusted_client(supplied_secret: str) -> bool:
    secret = get_handoff_secret()
    return bool(secret) and hmac.compare_digest(supplied_secret.encode(), secret.encode())


def create_session(persona: str) -> str:
    session = SESSION_PREFIX + secrets.token_urlsafe(32)
    with _lock:
        now = time.monotonic()
        while _sessions:
            oldest = next(iter(_sessions))
            if _sessions[oldest][0] > now and len(_sessions) < _MAX_PENDING:
                break
            _sessions.pop(oldest)
        _sessions[session] = (now + SESSION_TTL, persona)
    return session


def session_persona(session: str) -> str | None:
    with _lock:
        record = _sessions.get(session)
        if record is None:
            return None
        expiry, persona = record
        if time.monotonic() >= expiry:
            _sessions.pop(session)
            return None
        return persona


def revoke_session(session: str) -> None:
    with _lock:
        _sessions.pop(session, None)


def issue(persona: str, table: str, session: str = "") -> str:
    code = secrets.token_urlsafe(32)
    with _lock:
        now = time.monotonic()
        while _pending:
            oldest = next(iter(_pending))
            if _pending[oldest][0] > now and len(_pending) < _MAX_PENDING:
                break
            _pending.pop(oldest)
        _pending[code] = (now + _LIFETIME, persona, table, session)
    return code


def redeem(code: str, supplied_secret: str) -> tuple[str, str, str] | None:
    if not trusted_client(supplied_secret):
        return None
    with _lock:
        record = _pending.pop(code, None)
    if record is None:
        return None
    expiry, persona, table, session = record
    if time.monotonic() >= expiry or (session and session_persona(session) != persona):
        return None
    return persona, table, session

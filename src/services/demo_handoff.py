"""Short-lived, single-use sign-in codes for the joint development demo (Redis-backed)."""
from __future__ import annotations

import hmac
import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlencode

from src.config import get_dd_app_url, is_mock_auth_enabled, platform_auth_enabled

HANDOFF_PATH = "/api/v1/auth/demo-handoff"
SESSION_PREFIX = "demo-session-"
SESSION_TTL = 3600
_LIFETIME = 60
_PENDING_PREFIX = "portal:demo_handoff:code:"
_SESSION_PREFIX = "portal:demo_handoff:sess:"


def _redis():
    from src.db import get_runtime

    return get_runtime().redis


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
    _redis().set(f"{_SESSION_PREFIX}{session}", persona, ex=SESSION_TTL)
    return session


def session_persona(session: str) -> str | None:
    if not session:
        return None
    return _redis().get(f"{_SESSION_PREFIX}{session}")


def revoke_session(session: str) -> None:
    if session:
        _redis().delete(f"{_SESSION_PREFIX}{session}")


def issue(persona: str, table: str, session: str = "") -> str:
    code = secrets.token_urlsafe(32)
    payload = json.dumps({"persona": persona, "table": table, "session": session})
    _redis().set(f"{_PENDING_PREFIX}{code}", payload, ex=_LIFETIME)
    return code


def redeem(code: str, supplied_secret: str) -> tuple[str, str, str] | None:
    if not trusted_client(supplied_secret):
        return None
    raw = _redis().getdel(f"{_PENDING_PREFIX}{code}")
    if not raw:
        return None
    data = json.loads(raw)
    persona = str(data["persona"])
    table = str(data["table"])
    session = str(data["session"])
    if session and session_persona(session) != persona:
        return None
    return persona, table, session

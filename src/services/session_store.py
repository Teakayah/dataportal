"""Cryptographic server-side session store for BFF OIDC and mock authentication sessions."""
from __future__ import annotations

import secrets
import time
from threading import Lock
from typing import Any, Optional

SESSION_PREFIX = "sid-"
DEFAULT_SESSION_TTL = 3600
_MAX_SESSIONS = 4096

_sessions: dict[str, dict[str, Any]] = {}
_lock = Lock()


def create_session(
    *,
    oid: str,
    email: str,
    name: str,
    department: str,
    groups: list[str],
    roles: list[str],
    raw_token: Optional[str] = None,
    ttl_seconds: int = DEFAULT_SESSION_TTL,
    token_exp_epoch: Optional[int] = None,
) -> str:
    """Create a new server-side session keyed by a high-entropy cryptographic ID."""
    session_id = SESSION_PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    ttl = max(60, min(int(ttl_seconds), 86400))
    expires_at = now + ttl
    if token_exp_epoch is not None:
        expires_at = min(expires_at, float(token_exp_epoch))

    record = {
        "oid": oid,
        "email": email,
        "name": name,
        "department": department,
        "groups": list(groups),
        "roles": list(roles),
        "raw_token": raw_token,
        "expires_at": expires_at,
        "created_at": now,
    }
    with _lock:
        expired_keys = [k for k, v in _sessions.items() if v["expires_at"] <= now]
        for k in expired_keys:
            _sessions.pop(k, None)
        while len(_sessions) >= _MAX_SESSIONS:
            oldest = next(iter(_sessions))
            _sessions.pop(oldest, None)
        _sessions[session_id] = record
    return session_id


def get_session(session_id: str) -> Optional[dict[str, Any]]:
    """Return a shallow copy of the active session record, or ``None`` if missing/expired."""
    if not session_id or not session_id.startswith(SESSION_PREFIX):
        return None
    now = time.time()
    with _lock:
        record = _sessions.get(session_id)
        if record is None:
            return None
        if now >= float(record["expires_at"]):
            _sessions.pop(session_id, None)
            return None
        return {
            **record,
            "groups": list(record["groups"]),
            "roles": list(record["roles"]),
        }


def revoke_session(session_id: str) -> None:
    """Revoke and delete a session ID if present."""
    if not session_id:
        return
    with _lock:
        _sessions.pop(session_id, None)


def clear_sessions() -> None:
    """Remove all stored sessions (intended for test cleanup)."""
    with _lock:
        _sessions.clear()

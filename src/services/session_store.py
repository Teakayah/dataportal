"""Redis-backed cryptographic server-side session store for BFF OIDC and mock sessions."""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Optional

from platform_core.redis_client import InMemoryRedisClient, RedisClient, get_redis_client

from src.config import get_environment, get_redis_url

SESSION_PREFIX = "sid-"
DEFAULT_SESSION_TTL = 3600
_KEY_PREFIX = "portal:bff_session:"
_INDEX_KEY = "portal:bff_session_index"

_FALLBACK_REDIS: Optional[RedisClient] = None


def _redis() -> RedisClient:
    """Return the active Redis client from the storage runtime, or an ephemeral client."""
    global _FALLBACK_REDIS
    try:
        from src.db import get_runtime

        return get_runtime().redis
    except Exception:
        if _FALLBACK_REDIS is None:
            url = get_redis_url()
            allow_mem = True if get_environment() == "development" and not url else None
            _FALLBACK_REDIS = get_redis_client(url, allow_in_memory_fallback=allow_mem)
        return _FALLBACK_REDIS


def create_session(
    *,
    oid: str,
    email: str,
    name: str,
    department: str,
    groups: list[str],
    roles: list[str],
    raw_token: Optional[str] = None,
    msal_sid: Optional[str] = None,
    csrf_token: Optional[str] = None,
    ttl_seconds: int = DEFAULT_SESSION_TTL,
    token_exp_epoch: Optional[int] = None,
) -> str:
    """Create a new server-side session in Redis keyed by a cryptographic ID."""
    session_id = SESSION_PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    ttl = max(60, min(int(ttl_seconds), 86400))
    expires_at = now + ttl
    if token_exp_epoch is not None:
        expires_at = min(expires_at, float(token_exp_epoch))
    effective_ttl = max(1, int(expires_at - now))

    record = {
        "oid": oid,
        "email": email,
        "name": name,
        "department": department,
        "groups": list(groups),
        "roles": list(roles),
        "raw_token": raw_token,
        "msal_sid": msal_sid,
        "csrf_token": csrf_token or secrets.token_urlsafe(32),
        "expires_at": expires_at,
        "created_at": now,
    }
    client = _redis()
    client.set(f"{_KEY_PREFIX}{session_id}", json.dumps(record), ex=effective_ttl)
    # Prune expired index entries on write so Redis index cannot grow unboundedly
    existing_index = client.hgetall(_INDEX_KEY)
    expired_sids = [
        sid for sid, exp_raw in existing_index.items()
        if not exp_raw or float(exp_raw) <= now
    ]
    if expired_sids:
        client.hdel(_INDEX_KEY, *expired_sids)
    client.hset(_INDEX_KEY, session_id, str(expires_at))
    return session_id


def get_session(session_id: str) -> Optional[dict[str, Any]]:
    """Return a shallow copy of the active session record from Redis, or ``None``."""
    if not session_id or not session_id.startswith(SESSION_PREFIX):
        return None
    client = _redis()
    raw = client.get(f"{_KEY_PREFIX}{session_id}")
    if not raw:
        return None
    record = json.loads(raw)
    if time.time() >= float(record.get("expires_at", 0)):
        revoke_session(session_id)
        return None
    return {
        **record,
        "groups": list(record.get("groups") or []),
        "roles": list(record.get("roles") or []),
    }


def revoke_session(session_id: str) -> None:
    """Revoke and delete a session ID from Redis if present."""
    if not session_id:
        return
    client = _redis()
    client.delete(f"{_KEY_PREFIX}{session_id}")
    client.hdel(_INDEX_KEY, session_id)


def clear_sessions() -> None:
    """Remove all stored BFF sessions (intended for test cleanup)."""
    client = _redis()
    keys = list(client.hgetall(_INDEX_KEY).keys())
    if keys:
        client.delete(*(f"{_KEY_PREFIX}{k}" for k in keys))
        client.hdel(_INDEX_KEY, *keys)
    global _FALLBACK_REDIS
    if isinstance(_FALLBACK_REDIS, InMemoryRedisClient):
        _FALLBACK_REDIS = None

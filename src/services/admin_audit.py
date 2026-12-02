"""Admin audit trail, correlation ID, target environment, and Redis idempotency helpers."""
from __future__ import annotations

import uuid
from typing import Any, Optional

from platform_core.admin import (
    AuditEvent,
    IdempotencyGuard,
    ServiceStatus,
    require_target_environment,
    sanitize_audit_details,
    validate_target_environment,
)

from src.config import get_environment
from src.db import get_runtime

SERVICE_NAME = "data-portal"


def normalize_correlation_id(raw: Optional[str]) -> str:
    """Return a clean correlation ID from header input or generate a new UUIDv4."""
    if raw:
        cleaned = raw.replace("\r", "").replace("\n", "").replace("\x00", "").strip()
        if cleaned and len(cleaned) <= 128:
            return cleaned
    return str(uuid.uuid4())


def hash_request_payload(payload: Any) -> str:
    """Compute a deterministic SHA-256 hash of a JSON-serializable admin request body."""
    return IdempotencyGuard.compute_payload_hash(payload)


def record_admin_audit(
    *,
    correlation_id: str,
    actor_email: str,
    actor_role: str,
    action: str,
    resource: str,
    outcome: str,
    details: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Persist a sanitized admin audit event via ``platform_core.admin.AdminAuditStore``."""
    rt = get_runtime()
    event = AuditEvent(
        event_id=f"aud-{uuid.uuid4().hex[:12]}",
        correlation_id=correlation_id,
        service=SERVICE_NAME,
        environment=get_environment(),
        actor_email=actor_email,
        actor_role=actor_role,
        action=action,
        resource=resource,
        outcome=outcome,
        details=sanitize_audit_details(details),
    )
    saved = rt.audit_store.record_event(event)
    return saved.model_dump()


def list_admin_audit(
    *,
    correlation_id: Optional[str] = None,
    actor: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Query merged admin audit events (RO DuckDB + Redis overlay), newest first."""
    rt = get_runtime()
    # AdminAuditStore matches exact actor_email; preserve substring match when actor filter is partial
    events = rt.audit_store.list_events(
        correlation_id=correlation_id.strip() if correlation_id else None,
        action=action.strip() if action else None,
        limit=200 if actor else limit,
    )
    if actor:
        needle = actor.strip().lower()
        events = [e for e in events if needle in e.actor_email.lower()]
    safe_limit = max(1, min(int(limit), 200))
    return [e.model_dump() for e in events[:safe_limit]]


def execute_idempotent(
    operation,
    *,
    idempotency_key: Optional[str],
    actor_oid: str,
    action: str,
    payload: Any,
) -> dict[str, Any]:
    """Execute ``operation`` under atomic ``IdempotencyGuard.execute`` reservation."""
    clean_key = idempotency_key.strip()[:128] if idempotency_key and idempotency_key.strip() else None
    rt = get_runtime()
    return rt.idempotency.execute(
        operation,
        actor=actor_oid,
        action=action,
        idempotency_key=clean_key,
        payload=payload,
    )


async def execute_idempotent_async(
    coro_fn,
    *,
    idempotency_key: Optional[str],
    actor_oid: str,
    action: str,
    payload: Any,
) -> dict[str, Any]:
    """Async counterpart to ``IdempotencyGuard.execute`` with atomic NX reservation + CAS."""
    import json
    from fastapi import HTTPException

    clean_key = idempotency_key.strip()[:128] if idempotency_key and idempotency_key.strip() else None
    if not clean_key:
        code, body = await coro_fn()
        return {"status_code": code, "body": body}

    rt = get_runtime()
    guard = rt.idempotency
    key = guard._redis_key(actor_oid, action, clean_key)
    payload_hash = guard.compute_payload_hash(payload)
    reservation = json.dumps({"payload_hash": payload_hash, "pending": uuid.uuid4().hex})
    if not guard.redis.set(key, reservation, nx=True, ex=guard.ttl_seconds):
        cached = guard.check(actor=actor_oid, action=action, idempotency_key=clean_key, payload=payload)
        if cached is None:
            raise HTTPException(status_code=409, detail="Idempotency reservation changed. Retry the request.")
        return cached

    try:
        code, body = await coro_fn()
    except Exception:
        if guard.redis.get(key) == reservation:
            guard.redis.delete(key)
        raise
    response = {"status_code": code, "body": body}
    completed = json.dumps({"payload_hash": payload_hash, **response}, default=str)
    if not guard.redis.compare_and_set(key, reservation, completed, ttl_seconds=guard.ttl_seconds):
        raise HTTPException(status_code=409, detail="Idempotency reservation expired before the response was saved.")
    return response


def get_idempotent_response(
    idempotency_key: str,
    actor_oid: str,
    action: str,
    request_hash: str,
) -> Optional[tuple[int, Any]]:
    """Return ``(status_code, body)`` if ``(key, actor_oid, action)`` was already recorded."""
    rt = get_runtime()
    # We keep request_hash compatibility by checking IdempotencyGuard key directly
    raw = rt.redis.get(rt.idempotency._redis_key(actor_oid, action, idempotency_key))
    if not raw:
        return None
    import json

    record = json.loads(raw)
    if record.get("payload_hash") != request_hash:
        raise ValueError("Idempotency-Key already used with a different request payload.")
    return int(record.get("status_code", 200)), record.get("body")


def save_idempotent_response(
    idempotency_key: str,
    actor_oid: str,
    action: str,
    request_hash: str,
    status_code: int,
    response_body: Any,
) -> None:
    """Persist an idempotent admin response in Redis."""
    import json
    from platform_core.outbox import utc_now_iso

    rt = get_runtime()
    entry = {
        "payload_hash": request_hash,
        "status_code": int(status_code),
        "body": response_body,
        "recorded_at": utc_now_iso(),
    }
    rt.redis.set(
        rt.idempotency._redis_key(actor_oid, action, idempotency_key),
        json.dumps(entry, default=str),
        ex=rt.idempotency.ttl_seconds,
    )


__all__ = [
    "AuditEvent",
    "IdempotencyGuard",
    "SERVICE_NAME",
    "ServiceStatus",
    "execute_idempotent",
    "execute_idempotent_async",
    "get_idempotent_response",
    "hash_request_payload",
    "list_admin_audit",
    "normalize_correlation_id",
    "record_admin_audit",
    "require_target_environment",
    "sanitize_audit_details",
    "save_idempotent_response",
    "validate_target_environment",
]

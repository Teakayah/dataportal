"""Admin audit trail, correlation ID, target environment, and idempotency helpers."""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Optional

from src.config import get_environment
from src.db import _DB_LOCK, _utc_iso, get_connection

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
    serialized = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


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
    """Persist an admin audit event into ``user_data.admin_audit_log``."""
    event_id = f"aud-{uuid.uuid4().hex[:12]}"
    env = get_environment()
    created_at = _utc_iso()
    safe_details = details if isinstance(details, dict) else {}
    conn = get_connection()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.admin_audit_log
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                event_id,
                correlation_id,
                SERVICE_NAME,
                env,
                actor_email,
                actor_role,
                action,
                resource,
                outcome,
                created_at,
                json.dumps(safe_details),
            ],
        )
    return {
        "event_id": event_id,
        "correlation_id": correlation_id,
        "service": SERVICE_NAME,
        "environment": env,
        "actor_email": actor_email,
        "actor_role": actor_role,
        "action": action,
        "resource": resource,
        "outcome": outcome,
        "created_at": created_at,
        "details": safe_details,
    }


def list_admin_audit(
    *,
    correlation_id: Optional[str] = None,
    actor: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Query ``user_data.admin_audit_log`` with optional filters, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if correlation_id:
        clauses.append("correlation_id = ?")
        params.append(correlation_id.strip())
    if actor:
        clauses.append("LOWER(actor_email) LIKE ?")
        params.append(f"%{actor.strip().lower()}%")
    if action:
        clauses.append("action = ?")
        params.append(action.strip())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(int(limit), 200))
    params.append(safe_limit)

    conn = get_connection()
    with _DB_LOCK:
        rows = conn.execute(
            f"""
            SELECT event_id, correlation_id, service, environment, actor_email, actor_role,
                   action, resource, outcome, created_at, details_json
            FROM user_data.admin_audit_log
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [
        {
            "event_id": r[0],
            "correlation_id": r[1],
            "service": r[2],
            "environment": r[3],
            "actor_email": r[4],
            "actor_role": r[5],
            "action": r[6],
            "resource": r[7],
            "outcome": r[8],
            "created_at": r[9],
            "details": json.loads(r[10] or "{}"),
        }
        for r in rows
    ]


def get_idempotent_response(
    idempotency_key: str,
    actor_oid: str,
    action: str,
    request_hash: str,
) -> Optional[tuple[int, Any]]:
    """Return ``(status_code, body)`` if ``(key, actor_oid, action)`` was already recorded.

    Raises:
        ValueError: If the key is reused with a different ``request_hash``.
    """
    conn = get_connection()
    with _DB_LOCK:
        row = conn.execute(
            """
            SELECT request_hash, status_code, response_json
            FROM user_data.admin_idempotency
            WHERE idempotency_key = ? AND actor_oid = ? AND action = ?
            """,
            [idempotency_key, actor_oid, action],
        ).fetchone()
    if not row:
        return None
    if row[0] != request_hash:
        raise ValueError("Idempotency-Key already used with a different request payload.")
    return int(row[1]), json.loads(row[2])


def save_idempotent_response(
    idempotency_key: str,
    actor_oid: str,
    action: str,
    request_hash: str,
    status_code: int,
    response_body: Any,
) -> None:
    """Persist an idempotent admin response so repeated retries do not re-execute side effects."""
    conn = get_connection()
    now_iso = _utc_iso()
    serialized = json.dumps(response_body, default=str)
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.admin_idempotency
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (idempotency_key, actor_oid, action) DO NOTHING
            """,
            [idempotency_key, actor_oid, action, request_hash, int(status_code), serialized, now_iso],
        )

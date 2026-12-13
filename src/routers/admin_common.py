"""Shared role dependencies, target-environment checks, and idempotent mutation helpers for admin routers."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from platform_core.middleware import resolve_request_correlation_id

from src.auth import AuthenticatedUser, require_admin_role
from src.config import get_environment
from src.services.admin_audit import (
    execute_idempotent,
    execute_idempotent_async,
    record_admin_audit,
    validate_target_environment,
)

_require_ops_viewer = require_admin_role(
    "operations_viewer",
    "service_operator",
    "brand_administrator",
    "access_approver",
)
_require_service_operator = require_admin_role("service_operator")
_require_brand_admin = require_admin_role("brand_administrator")
_require_access_approver = require_admin_role("access_approver")


def _correlation_id(request: Request) -> str:
    return resolve_request_correlation_id(request)


def _check_target_environment(
    request: Request,
    actor: AuthenticatedUser,
    action: str,
    resource: str,
) -> None:
    target_env = request.headers.get("x-target-environment")
    if target_env is None:
        return
    active_env = get_environment()
    try:
        validate_target_environment(target_env, expected_env=active_env, required=False)
    except HTTPException:
        record_admin_audit(
            correlation_id=_correlation_id(request),
            actor_email=actor.email,
            actor_role=actor.primary_admin_role,
            action=action,
            resource=resource,
            outcome="rejected_environment_mismatch",
            details={"target_environment": target_env, "active_environment": active_env},
        )
        raise


def _run_idempotent_mutation(
    *,
    request: Request,
    actor: AuthenticatedUser,
    action: str,
    payload_for_hash: Any,
    fn,
    resource_fn,
    status_code: int = 200,
    details_fn=None,
) -> JSONResponse:
    """Run a synchronous admin mutation under atomic ``IdempotencyGuard.execute`` reservation."""
    cid = _correlation_id(request)
    raw_key = request.headers.get("idempotency-key")

    def _operation() -> tuple[int, Any]:
        result = fn()
        resource = resource_fn(result) if callable(resource_fn) else str(resource_fn)
        details = details_fn(result) if callable(details_fn) else {}
        record_admin_audit(
            correlation_id=cid,
            actor_email=actor.email,
            actor_role=actor.primary_admin_role,
            action=action,
            resource=resource,
            outcome="success",
            details=details,
        )
        return status_code, jsonable_encoder(result)

    outcome = execute_idempotent(
        _operation,
        idempotency_key=raw_key,
        actor_oid=actor.oid,
        action=action,
        payload=payload_for_hash,
    )
    return JSONResponse(status_code=outcome["status_code"], content=outcome["body"])


async def _run_idempotent_mutation_async(
    *,
    request: Request,
    actor: AuthenticatedUser,
    action: str,
    payload_for_hash: Any,
    coro_fn,
    resource_fn,
    status_code: int = 200,
    details_fn=None,
) -> JSONResponse:
    """Run an async admin mutation under atomic ``IdempotencyGuard`` NX reservation + CAS."""
    cid = _correlation_id(request)
    raw_key = request.headers.get("idempotency-key")

    async def _operation() -> tuple[int, Any]:
        result = await coro_fn()
        resource = resource_fn(result) if callable(resource_fn) else str(resource_fn)
        details = details_fn(result) if callable(details_fn) else {}
        record_admin_audit(
            correlation_id=cid,
            actor_email=actor.email,
            actor_role=actor.primary_admin_role,
            action=action,
            resource=resource,
            outcome="success",
            details=details,
        )
        return status_code, jsonable_encoder(result)

    outcome = await execute_idempotent_async(
        _operation,
        idempotency_key=raw_key,
        actor_oid=actor.oid,
        action=action,
        payload=payload_for_hash,
    )
    return JSONResponse(status_code=outcome["status_code"], content=outcome["body"])

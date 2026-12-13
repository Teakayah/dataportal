"""Scoped Admin management, status, audit, branding, and utilization analytics endpoints."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response

from src.auth import AuthenticatedUser, require_admin
from src.config import get_environment, get_git_sha
from src.db import _utc_iso, get_portal_status_metrics
from src.models import AdminAuditEventOut, AdminStatusResponse
from src.routers import admin_branding, admin_catalog
from src.routers.admin_common import (
    _check_target_environment,
    _correlation_id,
    _require_access_approver,
    _require_brand_admin,
    _require_ops_viewer,
    _require_service_operator,
    _run_idempotent_mutation,
    _run_idempotent_mutation_async,
)
from src.services.admin_audit import list_admin_audit
from src.services.analytics import (
    enqueue_databricks_utilization_sync,
    export_events_csv,
    get_utilization_insights,
)
from src.services.pbi_sync import run_powerbi_sync

__all__ = [
    "_check_target_environment",
    "_correlation_id",
    "_require_access_approver",
    "_require_brand_admin",
    "_require_ops_viewer",
    "_require_service_operator",
    "_run_idempotent_mutation",
    "_run_idempotent_mutation_async",
    "router",
]

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
router.include_router(admin_catalog.router)
router.include_router(admin_branding.router)


@router.get("/status", response_model=AdminStatusResponse)
async def admin_status(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_ops_viewer),
):
    """Return standardized service health, version, sync freshness, and metrics."""
    _check_target_environment(request, actor, "admin_status_read", "system:status")
    _correlation_id(request)
    checked_at = _utc_iso()
    try:
        db_info = get_portal_status_metrics()
        return AdminStatusResponse(
            service="data-portal",
            environment=get_environment(),
            version=request.app.version or "1.0.0",
            git_sha=get_git_sha(),
            status="healthy",
            checked_at=checked_at,
            last_successful_sync_at=db_info["last_successful_sync_at"],
            last_failure=None,
            metrics=db_info["metrics"],
            diagnostics_url="/health/ready",
        )
    except Exception as exc:
        logger.error("Admin status health probe degraded: %s", exc)
        return AdminStatusResponse(
            service="data-portal",
            environment=get_environment(),
            version=request.app.version or "1.0.0",
            git_sha=get_git_sha(),
            status="degraded",
            checked_at=checked_at,
            last_successful_sync_at=None,
            last_failure="Database connectivity check failed.",
            metrics={},
            diagnostics_url="/health/ready",
        )


@router.get("/audit", response_model=list[AdminAuditEventOut])
async def admin_audit_log(
    request: Request,
    correlation_id: Optional[str] = Query(default=None, max_length=128),
    actor_filter: Optional[str] = Query(default=None, alias="actor", max_length=160),
    action: Optional[str] = Query(default=None, max_length=120),
    limit: int = Query(50, ge=1, le=200),
    actor: AuthenticatedUser = Depends(_require_ops_viewer),
):
    """Query standardized administrative audit events with optional filters."""
    _check_target_environment(request, actor, "admin_audit_read", "system:audit")
    _correlation_id(request)
    return list_admin_audit(
        correlation_id=correlation_id,
        actor=actor_filter,
        action=action,
        limit=limit,
    )


@router.get("/analytics")
async def admin_analytics(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Return aggregated portal utilization metrics (DAU/WAU/MAU, top assets, search gaps)."""
    _check_target_environment(request, admin, "admin_analytics_read", "analytics")
    return get_utilization_insights(days=days)


@router.get("/analytics/export.csv")
async def export_analytics_csv(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Download raw ``portal_events`` telemetry over the past ``days`` as a CSV attachment."""
    _check_target_environment(request, admin, "admin_analytics_export", "analytics:csv")
    csv_body = export_events_csv(days=days)
    return Response(
        content=csv_body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="portal_utilization.csv"'},
    )


@router.post("/sync-utilization")
async def sync_utilization_to_databricks(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_service_operator),
):
    """Queue a 30-day utilization snapshot into ``user_data.pending_sync`` for Databricks write-back."""
    action = "sync_utilization"
    resource = "pending_sync:portal_utilization_snapshot"
    _check_target_environment(request, actor, action, resource)
    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={},
        fn=lambda: enqueue_databricks_utilization_sync(actor.email),
        resource_fn=resource,
        details_fn=lambda res: {"sync_id": res.get("sync_id"), "queue_depth": res.get("pending_queue_depth")},
    )


@router.post("/pbi-sync")
async def trigger_pbi_sync(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_service_operator),
):
    """Trigger hybrid Power BI Service Principal sync or curated catalog reconciliation."""
    action = "pbi_sync"
    resource = "catalog:powerbi"
    _check_target_environment(request, actor, action, resource)
    return await _run_idempotent_mutation_async(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={},
        coro_fn=lambda: run_powerbi_sync(actor.email),
        resource_fn=resource,
        details_fn=lambda res: {
            "sync_mode": res.get("sync_mode"),
            "workspaces_checked": res.get("workspaces_checked"),
            "dashboards_updated": res.get("dashboards_updated"),
        },
    )

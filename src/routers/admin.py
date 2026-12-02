"""Scoped Admin management, status, audit, branding, and utilization analytics endpoints."""
from __future__ import annotations

import hashlib
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from src.auth import AuthenticatedUser, require_admin, require_admin_role
from src.config import get_environment, get_git_sha
from src.db import (
    _utc_iso,
    create_announcement,
    delete_announcement,
    delete_dashboard,
    delete_workspace,
    get_portal_status_metrics,
    list_access_requests,
    list_all_known_groups,
    list_announcements_for_groups,
    resolve_access_request,
    upsert_dashboard,
    upsert_workspace,
)
from src.models import (
    AccessRequestOut,
    AccessRequestUpdate,
    AdminAuditEventOut,
    AdminStatusResponse,
    AnnouncementCreate,
    AnnouncementOut,
    BrandPreviewResponse,
    BrandProfileOut,
    BrandProfilePayload,
    BrandVersionOut,
    DashboardOut,
    DashboardUpsert,
    WorkspaceOut,
    WorkspaceUpsert,
)
from src.services.admin_audit import (
    execute_idempotent,
    execute_idempotent_async,
    list_admin_audit,
    normalize_correlation_id,
    record_admin_audit,
    validate_target_environment,
)
from src.services.analytics import (
    enqueue_databricks_utilization_sync,
    export_events_csv,
    get_utilization_insights,
)
from src.services.branding import (
    MAX_LOGO_BYTES,
    list_brand_profiles,
    preview_brand_profile,
    publish_brand_profile,
    reset_brand_profile,
    restore_brand_profile,
    save_brand_logo,
)
from src.services.pbi_sync import run_powerbi_sync

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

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
    existing = getattr(request.state, "correlation_id", None)
    if isinstance(existing, str) and existing:
        return existing
    cid = normalize_correlation_id(request.headers.get("x-correlation-id"))
    request.state.correlation_id = cid
    return cid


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


@router.post("/workspaces", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    request: Request,
    payload: WorkspaceUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Create a new curated Power BI workspace and assign its initial RBAC groups."""
    action = "workspace_create"
    _check_target_environment(request, admin, action, "workspace:new")
    raw_payload = payload.model_dump()
    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash=raw_payload,
        fn=lambda: upsert_workspace(raw_payload),
        resource_fn=lambda created: f"workspace:{created.get('workspace_id')}",
        status_code=status.HTTP_201_CREATED,
        details_fn=lambda created: {"name": created.get("name")},
    )


@router.put("/workspaces/{workspace_id}", response_model=WorkspaceOut)
async def update_workspace(
    request: Request,
    workspace_id: str,
    payload: WorkspaceUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Update an existing workspace's metadata and replace its RBAC group permissions."""
    action = "workspace_update"
    resource = f"workspace:{workspace_id}"
    _check_target_environment(request, admin, action, resource)
    data = payload.model_dump()
    data["workspace_id"] = workspace_id
    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash=data,
        fn=lambda: upsert_workspace(data),
        resource_fn=resource,
        details_fn=lambda updated: {"name": updated.get("name")},
    )


@router.delete("/workspaces/{workspace_id}")
async def remove_workspace(
    request: Request,
    workspace_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Delete a workspace and cascade-delete its dashboards and permissions."""
    action = "workspace_delete"
    resource = f"workspace:{workspace_id}"
    _check_target_environment(request, admin, action, resource)

    def _delete() -> dict[str, Any]:
        if not delete_workspace(workspace_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")
        return {"status": "deleted", "workspace_id": workspace_id}

    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash={"workspace_id": workspace_id},
        fn=_delete,
        resource_fn=resource,
    )


@router.post("/dashboards", response_model=DashboardOut, status_code=status.HTTP_201_CREATED)
async def create_dashboard(
    request: Request,
    payload: DashboardUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Create a new curated dashboard/report under an existing workspace."""
    action = "dashboard_create"
    _check_target_environment(request, admin, action, "dashboard:new")
    raw_payload = payload.model_dump()

    def _create() -> dict[str, Any]:
        try:
            return upsert_dashboard(raw_payload)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash=raw_payload,
        fn=_create,
        resource_fn=lambda created: f"dashboard:{created.get('dashboard_id')}",
        status_code=status.HTTP_201_CREATED,
        details_fn=lambda created: {"name": created.get("name")},
    )


@router.put("/dashboards/{dashboard_id}", response_model=DashboardOut)
async def update_dashboard(
    request: Request,
    dashboard_id: str,
    payload: DashboardUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Update an existing curated dashboard/report and its RBAC group permissions."""
    action = "dashboard_update"
    resource = f"dashboard:{dashboard_id}"
    _check_target_environment(request, admin, action, resource)
    data = payload.model_dump()
    data["dashboard_id"] = dashboard_id

    def _update() -> dict[str, Any]:
        try:
            return upsert_dashboard(data)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash=data,
        fn=_update,
        resource_fn=resource,
        details_fn=lambda updated: {"name": updated.get("name")},
    )


@router.delete("/dashboards/{dashboard_id}")
async def remove_dashboard(
    request: Request,
    dashboard_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Delete a dashboard and its associated permissions."""
    action = "dashboard_delete"
    resource = f"dashboard:{dashboard_id}"
    _check_target_environment(request, admin, action, resource)

    def _delete() -> dict[str, Any]:
        if not delete_dashboard(dashboard_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dashboard not found.")
        return {"status": "deleted", "dashboard_id": dashboard_id}

    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash={"dashboard_id": dashboard_id},
        fn=_delete,
        resource_fn=resource,
    )


@router.get("/announcements", response_model=list[AnnouncementOut])
async def list_all_announcements(
    request: Request,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """List all active portal announcements across all organizational security groups."""
    _check_target_environment(request, admin, "announcements_read", "announcements")
    groups = sorted(set(list_all_known_groups()) | {"SELECT_ALL_USERS"})
    return list_announcements_for_groups(groups)


@router.post("/announcements", response_model=AnnouncementOut, status_code=status.HTTP_201_CREATED)
async def add_announcement(
    request: Request,
    payload: AnnouncementCreate,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Publish a new active announcement targeted at specific security groups."""
    action = "announcement_create"
    _check_target_environment(request, admin, action, "announcement:new")
    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash=payload.model_dump(),
        fn=lambda: create_announcement(
            title=payload.title,
            body=payload.body,
            category=payload.category,
            target_groups=payload.target_groups,
            actor_email=admin.email,
        ),
        resource_fn=lambda created: f"announcement:{created['announcement_id']}",
        status_code=status.HTTP_201_CREATED,
        details_fn=lambda created: {"title": created["title"]},
    )


@router.delete("/announcements/{announcement_id}")
async def remove_announcement(
    request: Request,
    announcement_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Delete an announcement by ID."""
    action = "announcement_delete"
    resource = f"announcement:{announcement_id}"
    _check_target_environment(request, admin, action, resource)

    def _delete() -> dict[str, Any]:
        if not delete_announcement(announcement_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Announcement not found.")
        return {"status": "deleted", "announcement_id": announcement_id}

    return _run_idempotent_mutation(
        request=request,
        actor=admin,
        action=action,
        payload_for_hash={"announcement_id": announcement_id},
        fn=_delete,
        resource_fn=resource,
    )


@router.get("/access-requests", response_model=list[AccessRequestOut])
async def get_all_access_requests(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_access_approver),
):
    """List all user access requests across the portal, newest first."""
    _check_target_environment(request, actor, "access_requests_read", "access_requests")
    return list_access_requests()


@router.put("/access-requests/{request_id}", response_model=AccessRequestOut)
async def update_access_request(
    request: Request,
    request_id: str,
    payload: AccessRequestUpdate,
    actor: AuthenticatedUser = Depends(_require_access_approver),
):
    """Approve or reject an access request, optionally granting ``VIEW`` access to a group."""
    action = "access_request_resolve"
    resource = f"access_request:{request_id}"
    _check_target_environment(request, actor, action, resource)
    normalized_status = "rejected" if payload.status == "denied" else payload.status

    def _resolve() -> dict[str, Any]:
        updated = resolve_access_request(
            request_id=request_id,
            status_val=normalized_status,
            actor_email=actor.email,
            grant_group=payload.grant_group,
        )
        if not updated:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access request not found.")
        return updated

    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={"request_id": request_id, **payload.model_dump()},
        fn=_resolve,
        resource_fn=resource,
        details_fn=lambda _u: {"decision": payload.status, "grant_group": payload.grant_group},
    )


@router.get("/brand/profiles", response_model=list[BrandVersionOut])
async def admin_list_brand_profiles(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """List all versioned company brand profiles, newest first."""
    _check_target_environment(request, actor, "brand_profiles_read", "brand:profiles")
    return list_brand_profiles()


@router.post("/brand/preview", response_model=BrandPreviewResponse)
async def admin_preview_brand_profile(
    request: Request,
    payload: BrandProfilePayload,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Validate candidate brand tokens and WCAG 2.1 AA contrast ratios without persisting."""
    _check_target_environment(request, actor, "brand_preview", "brand:preview")
    try:
        return preview_brand_profile(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/brand/publish", response_model=BrandProfileOut)
async def admin_publish_brand_profile(
    request: Request,
    payload: BrandProfilePayload,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Validate WCAG 2.1 AA contrast and persist a new active company brand profile version."""
    action = "brand_publish"
    resource = "brand:active"
    _check_target_environment(request, actor, action, resource)
    raw_payload = payload.model_dump(exclude_none=True)

    def _publish() -> dict[str, Any]:
        try:
            return publish_brand_profile(raw_payload, actor_email=actor.email)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash=raw_payload,
        fn=_publish,
        resource_fn=lambda published: f"brand:v{published['version']}",
        details_fn=lambda published: {"version": published["version"], "company_name": published["company_name"]},
    )


@router.post("/brand/restore/{version}", response_model=BrandProfileOut)
async def admin_restore_brand_profile(
    request: Request,
    version: int,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Restore a prior brand profile version as a new active version."""
    action = "brand_restore"
    resource = f"brand:v{version}"
    _check_target_environment(request, actor, action, resource)

    def _restore() -> dict[str, Any]:
        restored = restore_brand_profile(version, actor_email=actor.email)
        if not restored:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brand version {version} not found.")
        return restored

    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={"version": version},
        fn=_restore,
        resource_fn=lambda restored: f"brand:v{restored['version']}",
        details_fn=lambda restored: {"restored_from": version, "new_version": restored["version"]},
    )


@router.post("/brand/reset", response_model=BrandProfileOut)
async def admin_reset_brand_profile(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Reset the active company brand profile to default editorial tokens."""
    action = "brand_reset"
    resource = "brand:active"
    _check_target_environment(request, actor, action, resource)
    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={},
        fn=lambda: reset_brand_profile(actor_email=actor.email),
        resource_fn=lambda reset: f"brand:v{reset['version']}",
        details_fn=lambda reset: {"version": reset["version"]},
    )


@router.post("/brand/logo")
async def admin_upload_brand_logo(
    request: Request,
    file: UploadFile = File(...),
    alt_en: str = Form(...),
    alt_fr: str = Form(...),
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Upload and validate a PNG/JPEG/WEBP company logo (<= 256 KB, magic-byte checked)."""
    action = "brand_logo_upload"
    resource = "brand:logo"
    _check_target_environment(request, actor, action, resource)

    raw_bytes = await file.read(MAX_LOGO_BYTES + 1)
    if len(raw_bytes) > MAX_LOGO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Logo exceeds maximum size of {MAX_LOGO_BYTES // 1024} KB.",
        )

    def _upload() -> dict[str, Any]:
        try:
            return save_brand_logo(raw_bytes, alt_en=alt_en, alt_fr=alt_fr, actor_email=actor.email)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    digest = hashlib.sha256(raw_bytes).hexdigest()
    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={"sha256": digest, "alt_en": alt_en, "alt_fr": alt_fr},
        fn=_upload,
        resource_fn=lambda saved: f"brand:logo:{saved['asset_id']}",
        details_fn=lambda saved: {
            "asset_id": saved["asset_id"],
            "content_type": saved["content_type"],
            "size_bytes": saved["size_bytes"],
        },
    )

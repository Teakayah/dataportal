"""Admin catalog, announcements, and access-request management endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.auth import AuthenticatedUser, require_admin
from src.db import (
    create_announcement,
    delete_announcement,
    delete_dashboard,
    delete_workspace,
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
    AnnouncementCreate,
    AnnouncementOut,
    DashboardOut,
    DashboardUpsert,
    WorkspaceOut,
    WorkspaceUpsert,
)
from src.routers.admin_common import (
    _check_target_environment,
    _require_access_approver,
    _run_idempotent_mutation,
)

router = APIRouter()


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

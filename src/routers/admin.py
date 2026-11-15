"""Admin management and utilization analytics endpoints (strictly gated by ``require_admin``)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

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
from src.services.analytics import (
    enqueue_databricks_utilization_sync,
    export_events_csv,
    get_utilization_insights,
)
from src.services.pbi_sync import run_powerbi_sync

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/analytics")
async def admin_analytics(
    days: int = Query(30, ge=1, le=365),
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Return aggregated portal utilization metrics (DAU/WAU/MAU, top assets, search gaps)."""
    return get_utilization_insights(days=days)


@router.get("/analytics/export.csv")
async def export_analytics_csv(
    days: int = Query(30, ge=1, le=365),
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Download raw ``portal_events`` telemetry over the past ``days`` as a CSV attachment."""
    csv_body = export_events_csv(days=days)
    return Response(
        content=csv_body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="portal_utilization.csv"'},
    )


@router.post("/sync-utilization")
async def sync_utilization_to_databricks(admin: AuthenticatedUser = Depends(require_admin)):
    """Queue a 30-day utilization snapshot into ``user_data.pending_sync`` for Databricks write-back."""
    return enqueue_databricks_utilization_sync(admin.email)


@router.post("/pbi-sync")
async def trigger_pbi_sync(admin: AuthenticatedUser = Depends(require_admin)):
    """Trigger hybrid Power BI Service Principal sync or curated catalog reconciliation."""
    return await run_powerbi_sync(admin.email)


@router.post("/workspaces", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Create a new curated Power BI workspace and assign its initial RBAC groups."""
    return upsert_workspace(payload.model_dump())


@router.put("/workspaces/{workspace_id}", response_model=WorkspaceOut)
async def update_workspace(
    workspace_id: str,
    payload: WorkspaceUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Update an existing workspace's metadata and replace its RBAC group permissions."""
    data = payload.model_dump()
    data["workspace_id"] = workspace_id
    return upsert_workspace(data)


@router.delete("/workspaces/{workspace_id}")
async def remove_workspace(
    workspace_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Delete a workspace and cascade-delete its dashboards and permissions.

    Raises:
        HTTPException: 404 if ``workspace_id`` is not found.
    """
    deleted = delete_workspace(workspace_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")
    return {"status": "deleted", "workspace_id": workspace_id}


@router.post("/dashboards", response_model=DashboardOut, status_code=status.HTTP_201_CREATED)
async def create_dashboard(
    payload: DashboardUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Create a new curated dashboard/report under an existing workspace.

    Raises:
        HTTPException: 400 if the parent ``workspace_id`` does not exist.
    """
    try:
        return upsert_dashboard(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.put("/dashboards/{dashboard_id}", response_model=DashboardOut)
async def update_dashboard(
    dashboard_id: str,
    payload: DashboardUpsert,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Update an existing curated dashboard/report and its RBAC group permissions.

    Raises:
        HTTPException: 400 if the referenced ``workspace_id`` does not exist.
    """
    data = payload.model_dump()
    data["dashboard_id"] = dashboard_id
    try:
        return upsert_dashboard(data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.delete("/dashboards/{dashboard_id}")
async def remove_dashboard(
    dashboard_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Delete a dashboard and its associated permissions.

    Raises:
        HTTPException: 404 if ``dashboard_id`` is not found.
    """
    deleted = delete_dashboard(dashboard_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dashboard not found.")
    return {"status": "deleted", "dashboard_id": dashboard_id}


@router.get("/announcements", response_model=list[AnnouncementOut])
async def list_all_announcements(admin: AuthenticatedUser = Depends(require_admin)):
    """List all active portal announcements across all organizational security groups."""
    groups = sorted(set(list_all_known_groups()) | {"SELECT_ALL_USERS"})
    return list_announcements_for_groups(groups)


@router.post("/announcements", response_model=AnnouncementOut, status_code=status.HTTP_201_CREATED)
async def add_announcement(
    payload: AnnouncementCreate,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Publish a new active announcement targeted at specific security groups."""
    return create_announcement(
        title=payload.title,
        body=payload.body,
        category=payload.category,
        target_groups=payload.target_groups,
        actor_email=admin.email,
    )


@router.delete("/announcements/{announcement_id}")
async def remove_announcement(
    announcement_id: str,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Delete an announcement by ID.

    Raises:
        HTTPException: 404 if ``announcement_id`` is not found.
    """
    if not delete_announcement(announcement_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Announcement not found.")
    return {"status": "deleted", "announcement_id": announcement_id}


@router.get("/access-requests", response_model=list[AccessRequestOut])
async def get_all_access_requests(admin: AuthenticatedUser = Depends(require_admin)):
    """List all user access requests across the portal, newest first."""
    return list_access_requests()


@router.put("/access-requests/{request_id}", response_model=AccessRequestOut)
async def update_access_request(
    request_id: str,
    payload: AccessRequestUpdate,
    admin: AuthenticatedUser = Depends(require_admin),
):
    """Approve or reject an access request, optionally granting ``VIEW`` access to a group.

    Raises:
        HTTPException: 404 if ``request_id`` is not found.
    """
    updated = resolve_access_request(
        request_id=request_id,
        status_val=payload.status,
        actor_email=admin.email,
        grant_group=payload.grant_group,
    )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access request not found.")
    return updated

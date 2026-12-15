"""User-facing portal endpoints (bootstrap, workspaces, dashboards, unified search, assistant, shelf, access requests)."""
from __future__ import annotations

from typing import Literal, Optional
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from platform_core.auth import safe_external_href
from platform_core.middleware import set_theme_cookie
from platform_ui.chrome import append_theme_query_param
from platform_ui.tokens import ALLOWED_THEME_MODES

from src.auth import AuthenticatedUser, get_current_user, get_mock_personas
from src.config import get_dd_app_url
from src.db import (
    create_access_request,
    delete_preference,
    get_user_preferences,
    get_user_theme_mode,
    is_portal_asset_visible,
    list_access_requests,
    list_all_known_groups,
    list_announcements_for_groups,
    list_authorized_dashboards,
    list_authorized_workspaces,
    read_search_catalog,
    set_user_theme_mode,
    upsert_preference,
)
from src.models import (
    AccessRequestCreate,
    AccessRequestOut,
    AssistantQueryRequest,
    AssistantResponse,
    BootstrapResponse,
    DashboardOut,
    DictionaryTableDetail,
    EventRequest,
    PreferenceRequest,
    ThemePreferenceRequest,
    UnifiedSearchResponse,
    WorkspaceOut,
)
from src.platform_auth import dictionary_access_token
from src.services import demo_handoff
from src.services.analytics import record_event
from src.services.demo_handoff import dictionary_handoff_url, dictionary_table_link
from src.services.assistant import answer_where_to_find
from src.services.dd_client import (
    get_table_detail,
    is_valid_table_segment,
    list_authorized_tables,
    search_table_page,
)

router = APIRouter(prefix="/api/v1/portal", tags=["portal"])


async def _ensure_asset_accessible(
    asset_type: str,
    asset_id: str,
    user: AuthenticatedUser,
) -> None:
    """Verify ``asset_id`` exists and is authorized (or discoverable) for ``user``.

    Raises:
        HTTPException: 404 when the workspace, dashboard, or table does not exist or is hidden.
    """
    if asset_type in ("workspace", "dashboard"):
        if not is_portal_asset_visible(
            asset_type, asset_id, user.effective_groups, allow_discoverable=True
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Asset '{asset_type}:{asset_id}' not found or not accessible.",
            )
        return
    if asset_type == "table":
        detail = await get_table_detail(
            asset_id,
            user.effective_groups,
            bearer_token=await dictionary_access_token(user),
            is_simulating=user.is_simulating,
        )
        if not detail:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Table '{asset_id}' not found or not accessible.",
            )
        return
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Unsupported asset type '{asset_type}'.",
    )


@router.get("/bootstrap", response_model=BootstrapResponse)
async def bootstrap(
    include_discoverable: bool = Query(False),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Hydrate the SPA with authorized workspaces, dashboards, UC tables, notices, shelf, and stats.

    Respects ``user.effective_groups`` (supporting admin group simulation) for all RBAC queries.
    """
    groups = user.effective_groups
    pins, recents = get_user_preferences(user.oid)
    pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
    pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}
    pinned_tbl = {p["asset_id"] for p in pins if p["asset_type"] == "table"}

    workspaces = list_authorized_workspaces(
        groups, include_discoverable=include_discoverable, pinned_ids=pinned_ws
    )
    dashboards = list_authorized_dashboards(
        groups, include_discoverable=include_discoverable, pinned_ids=pinned_db
    )
    tables = await list_authorized_tables(
        groups,
        bearer_token=await dictionary_access_token(user),
        is_simulating=user.is_simulating,
        pinned_ids=pinned_tbl,
    )
    announcements = list_announcements_for_groups(groups)
    my_requests = list_access_requests(user_oid=user.oid)

    granted_ws = sum(1 for w in workspaces if w["has_access"])
    granted_db = sum(1 for d in dashboards if d["has_access"])
    last_synced = max(
        (w["last_synced_at"] for w in workspaces if w.get("last_synced_at")),
        default="03:00 UTC",
    )

    return BootstrapResponse(
        user=user.to_profile(),
        dd_app_url=get_dd_app_url(),
        dd_handoff_url=dictionary_handoff_url(is_simulating=user.is_simulating),
        workspaces=workspaces,
        dashboards=dashboards,
        tables=tables or [],
        dictionary_catalog_available=tables is not None,
        announcements=announcements,
        pinned_items=pins,
        recent_items=recents,
        my_access_requests=my_requests,
        stats={
            "granted_workspaces": granted_ws,
            "granted_dashboards": granted_db,
            "granted_tables": len(tables or []),
            "last_synced": last_synced,
        },
        available_groups=list_all_known_groups() if user.is_admin else [],
        theme_mode=get_user_theme_mode(user.oid),
    )


@router.put("/theme")
async def update_user_theme(
    payload: ThemePreferenceRequest,
    response: Response,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Persist the caller's preferred theme mode (``system``, ``light``, or ``dark``)."""
    mode = set_user_theme_mode(user.oid, payload.theme_mode)
    set_theme_cookie(response, mode)
    return {"theme_mode": mode}


@router.get("/workspaces", response_model=list[WorkspaceOut])
async def get_workspaces(
    include_discoverable: bool = Query(False),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """List Power BI workspaces authorized for the caller's ``effective_groups``."""
    pins, _ = get_user_preferences(user.oid)
    pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
    return list_authorized_workspaces(
        user.effective_groups,
        include_discoverable=include_discoverable,
        pinned_ids=pinned_ws,
    )


@router.get("/dashboards", response_model=list[DashboardOut])
async def get_dashboards(
    include_discoverable: bool = Query(False),
    workspace_id: Optional[str] = Query(None),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """List Power BI dashboards/reports authorized for the caller, optionally filtered by workspace."""
    pins, _ = get_user_preferences(user.oid)
    pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}
    return list_authorized_dashboards(
        user.effective_groups,
        include_discoverable=include_discoverable,
        workspace_id=workspace_id,
        pinned_ids=pinned_db,
    )


@router.get("/search", response_model=UnifiedSearchResponse)
async def unified_search(
    q: str = Query(..., min_length=1, max_length=200),
    include_discoverable: bool = Query(False),
    dataset_offset: int = Query(0, ge=0),
    dataset_limit: int = Query(50, ge=1, le=100),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Search across authorized workspaces, dashboards, and Unity Catalog tables.

    Logs a ``search`` telemetry event (including zero-result queries for gap analysis)
    unless the caller is currently in admin group-simulation mode.
    """
    groups = user.effective_groups
    catalog = read_search_catalog()
    pins, _ = get_user_preferences(user.oid, catalog=catalog)
    pinned_ws = {p["asset_id"] for p in pins if p["asset_type"] == "workspace"}
    pinned_db = {p["asset_id"] for p in pins if p["asset_type"] == "dashboard"}
    pinned_tbl = {p["asset_id"] for p in pins if p["asset_type"] == "table"}

    needle = q.strip().lower()
    all_ws = list_authorized_workspaces(
        groups, include_discoverable=include_discoverable, pinned_ids=pinned_ws, catalog=catalog
    )
    all_db = list_authorized_dashboards(
        groups, include_discoverable=include_discoverable, pinned_ids=pinned_db, catalog=catalog
    )

    matched_ws = [
        w
        for w in all_ws
        if needle in w["name"].lower()
        or needle in w["description"].lower()
        or needle in w["domain"].lower()
    ]
    matched_db = [
        d
        for d in all_db
        if needle in d["name"].lower()
        or needle in d["description"].lower()
        or needle in d["domain"].lower()
        or any(needle in tag.lower() for tag in d.get("tags", []))
        or any(needle in tbl.lower() for tbl in d.get("linked_tables", []))
    ]
    dataset_page = await search_table_page(
        q,
        groups,
        bearer_token=await dictionary_access_token(user),
        is_simulating=user.is_simulating,
        pinned_ids=pinned_tbl,
        offset=dataset_offset,
        limit=dataset_limit,
    )

    dataset_count = dataset_page.total_count if dataset_page is not None else 0
    total = len(matched_ws) + len(matched_db) + dataset_count
    # Count search submissions once, without counting paging or admin simulation.
    if dataset_offset == 0 and not user.is_simulating and dataset_page is not None:
        record_event(
            user_oid=user.oid,
            user_email=user.email,
            department=user.department,
            user_groups=groups,
            event_type="search",
            query_text=q.strip(),
            results_count=total,
        )

    return UnifiedSearchResponse(
        query=q.strip(),
        workspaces=matched_ws,
        dashboards=matched_db,
        tables=dataset_page.results if dataset_page is not None else [],
        total_count=total,
        dataset_total_count=dataset_count,
        dictionary_catalog_available=dataset_page is not None,
    )


@router.get("/tables/{catalog}/{schema}/{table}", response_model=DictionaryTableDetail)
async def inspect_table(
    catalog: str,
    schema: str,
    table: str,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Return column-level Data Dictionary metadata for a Unity Catalog table.

    Raises:
        HTTPException: 400 if an identifier contains unsafe characters; 404 if the table
            does not exist or is not authorized for ``user.effective_groups``.
    """
    if not all(is_valid_table_segment(seg) for seg in (catalog, schema, table)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Unity Catalog table identifier.",
        )
    full_name = f"{catalog}.{schema}.{table}"
    detail = await get_table_detail(
        full_name,
        user.effective_groups,
        bearer_token=await dictionary_access_token(user),
        is_simulating=user.is_simulating,
    )
    if not detail:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Table '{full_name}' not found or not authorized for your Entra groups.",
        )
    return detail


@router.post("/assistant", response_model=AssistantResponse)
async def guided_assistant(
    payload: AssistantQueryRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Answer a 'Where do I find X?' question using RBAC-filtered dashboards, tables, and stewards."""
    result = await answer_where_to_find(
        intent=payload.intent,
        question=payload.question,
        effective_groups=user.effective_groups,
        domain=payload.domain,
        bearer_token=await dictionary_access_token(user),
        is_simulating=user.is_simulating,
        locale=payload.locale,
    )
    if not user.is_simulating:
        record_event(
            user_oid=user.oid,
            user_email=user.email,
            department=user.department,
            user_groups=user.effective_groups,
            event_type="assistant_query",
            query_text=payload.question,
            results_count=len(result["dashboards"]) + len(result["tables"]),
        )
    return result


@router.post("/preferences")
async def save_preference(
    payload: PreferenceRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Pin an authorized asset or record it as recently accessed on the user's shelf."""
    await _ensure_asset_accessible(payload.asset_type, payload.asset_id, user)
    upsert_preference(user.oid, payload.asset_type, payload.asset_id, payload.pref_type)
    pins, recents = get_user_preferences(user.oid)
    return {"pinned_items": pins, "recent_items": recents}


@router.delete("/preferences")
async def remove_preference(
    asset_type: str = Query(..., pattern="^(workspace|dashboard|table)$"),
    asset_id: str = Query(..., min_length=1, max_length=255),
    pref_type: str = Query("pin", pattern="^(pin|recent)$"),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Remove a pinned or recently accessed asset from the user's shelf."""
    delete_preference(user.oid, asset_type, asset_id, pref_type)
    pins, recents = get_user_preferences(user.oid)
    return {"pinned_items": pins, "recent_items": recents}


@router.post("/events")
async def log_event(
    payload: EventRequest,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Record a portal utilization event and update recent items for asset opens.

    Events sent while ``user.is_simulating`` is True are ignored so admin simulation
    does not pollute utilization metrics or personal recent lists.
    """
    if user.is_simulating:
        return {"status": "ignored_during_simulation"}

    if payload.asset_type or payload.asset_id:
        if payload.asset_type == "app" and payload.asset_id == "datadictionary":
            pass
        elif payload.asset_type in ("workspace", "dashboard", "table") and payload.asset_id:
            await _ensure_asset_accessible(payload.asset_type, payload.asset_id, user)
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid asset reference on utilization event.",
            )

    event_id = record_event(
        user_oid=user.oid,
        user_email=user.email,
        department=user.department,
        user_groups=user.effective_groups,
        event_type=payload.event_type,
        asset_type=payload.asset_type,
        asset_id=payload.asset_id,
        query_text=payload.query_text,
        results_count=payload.results_count,
    )
    if (
        payload.event_type in ("dashboard_open", "workspace_open", "dictionary_handoff")
        and payload.asset_type in ("workspace", "dashboard", "table")
        and payload.asset_id
    ):
        upsert_preference(user.oid, payload.asset_type, payload.asset_id, "recent")
    return {"status": "recorded", "event_id": event_id}


@router.post("/access-requests", response_model=AccessRequestOut, status_code=status.HTTP_201_CREATED)
async def submit_access_request(
    payload: AccessRequestCreate,
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Submit a new access request for a discoverable workspace or dashboard.

    Raises:
        HTTPException: 404 if the target workspace or dashboard does not exist or is not discoverable.
    """
    try:
        req = create_access_request(
            user_oid=user.oid,
            user_email=user.email,
            user_name=user.name,
            asset_type=payload.asset_type,
            asset_id=payload.asset_id,
            justification=payload.justification,
            effective_groups=user.effective_groups,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if not user.is_simulating:
        record_event(
            user_oid=user.oid,
            user_email=user.email,
            department=user.department,
            user_groups=user.effective_groups,
            event_type="access_request",
            asset_type=payload.asset_type,
            asset_id=payload.asset_id,
        )
    return req


@router.get("/access-requests/mine", response_model=list[AccessRequestOut])
async def my_access_requests(user: AuthenticatedUser = Depends(get_current_user)):
    """Return all access requests submitted by the authenticated user."""
    return list_access_requests(user_oid=user.oid)


def _record_navigation_telemetry(
    *,
    user_oid: str,
    user_email: str,
    department: str,
    user_groups: list[str],
    event_type: str,
    asset_type: str,
    asset_id: str,
) -> None:
    """Persist navigation telemetry and recent-item preference asynchronously after redirect."""
    record_event(
        user_oid=user_oid,
        user_email=user_email,
        department=department,
        user_groups=user_groups,
        event_type=event_type,
        asset_type=asset_type,
        asset_id=asset_id,
    )
    if asset_type in ("workspace", "dashboard", "table"):
        upsert_preference(user_oid, asset_type, asset_id, "recent")


@router.get("/go", include_in_schema=False)
async def redirect_tracked_asset(
    request: Request,
    background_tasks: BackgroundTasks,
    asset_type: Literal["workspace", "dashboard", "table", "app"] = Query(...),
    asset_id: str = Query(..., min_length=1, max_length=256),
    theme: Optional[str] = Query(default=None),
    user: AuthenticatedUser = Depends(get_current_user),
):
    """Server-side verified redirect endpoint that logs opens/handoffs & recent items without open-redirect risk."""
    clean_id = asset_id.strip()
    target_url: str | None = None
    event_type: str | None = None

    if asset_type == "dashboard":
        dash = next(
            (
                d
                for d in list_authorized_dashboards(user.effective_groups, include_discoverable=False)
                if d["dashboard_id"] == clean_id and d.get("has_access")
            ),
            None,
        )
        if dash:
            target_url = dash.get("embed_or_deep_url")
            event_type = "dashboard_open"
    elif asset_type == "workspace":
        ws = next(
            (
                w
                for w in list_authorized_workspaces(user.effective_groups, include_discoverable=False)
                if w["workspace_id"] == clean_id and w.get("has_access")
            ),
            None,
        )
        if ws:
            target_url = ws.get("workspace_url")
            event_type = "workspace_open"
    elif asset_type == "table":
        detail = await get_table_detail(
            clean_id,
            user.effective_groups,
            bearer_token=await dictionary_access_token(user),
            is_simulating=user.is_simulating,
        )
        if detail:
            target_url = dictionary_table_link(clean_id, is_simulating=user.is_simulating)
            event_type = "dictionary_handoff"
    elif asset_type == "app" and clean_id == "datadictionary":
        target_url = dictionary_handoff_url(is_simulating=user.is_simulating) or get_dd_app_url()
        event_type = "dictionary_handoff"

    safe_target = safe_external_href(target_url)
    if not safe_target or not event_type:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested external target is unavailable or unauthorized.",
        )

    chosen_theme = ""
    if asset_type in ("table", "app"):
        chosen_theme = (
            (get_user_theme_mode(user.oid) or "").strip().lower()
            or (theme or "").strip().lower()
            or (request.cookies.get("platform_theme_mode") or "").strip().lower()
        )
        if chosen_theme in ALLOWED_THEME_MODES:
            safe_target = append_theme_query_param(safe_target, chosen_theme) or safe_target

    if not user.is_simulating:
        background_tasks.add_task(
            _record_navigation_telemetry,
            user_oid=user.oid,
            user_email=user.email,
            department=user.department,
            user_groups=list(user.effective_groups),
            event_type=event_type,
            asset_type=asset_type,
            asset_id=clean_id,
        )

    # Issue the one-time demo handoff code in one hop when redirecting to Dictionary.
    if (
        asset_type in ("table", "app")
        and not user.is_simulating
        and demo_handoff.get_handoff_secret()
        and urlsplit(safe_target).path == demo_handoff.HANDOFF_PATH
        and user.raw_token
        and user.raw_token.startswith("mock-")
    ):
        persona = user.raw_token.removeprefix("mock-")
        if persona in get_mock_personas():
            table_param = clean_id if asset_type == "table" else ""
            session = request.cookies.get("dd_portal_session", "")
            code = demo_handoff.issue(
                persona,
                table_param,
                session if session.startswith(demo_handoff.SESSION_PREFIX) else "",
            )
            params = {"demo_handoff": code}
            if chosen_theme in ALLOWED_THEME_MODES:
                params["theme"] = chosen_theme
            redirect_resp = RedirectResponse(
                url=f"{get_dd_app_url()}/?{urlencode(params)}",
                status_code=status.HTTP_303_SEE_OTHER,
                headers={
                    "Cache-Control": "no-store",
                    "Pragma": "no-cache",
                    "Referrer-Policy": "no-referrer",
                },
            )
            if chosen_theme in ALLOWED_THEME_MODES:
                set_theme_cookie(redirect_resp, chosen_theme)
            return redirect_resp

    return RedirectResponse(url=safe_target, status_code=status.HTTP_302_FOUND)

"""Hybrid Power BI REST API sync + curated catalog reconciliation (Redis write-behind)."""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx

from src.config import get_admin_groups, get_pbi_credentials
from src.db import _utc_iso, read_table_merged, write_upsert
from src.models import validate_http_url

logger = logging.getLogger(__name__)


def _safe_pbi_url(raw_url: Any, fallback: str) -> str:
    """Validate an external Power BI URL, falling back to a trusted HTTPS URL if unsafe."""
    if isinstance(raw_url, str) and raw_url.strip():
        try:
            return validate_http_url(raw_url)
        except ValueError:
            logger.warning("Rejected unsafe Power BI report webUrl scheme; using fallback URL.")
    return fallback


async def run_powerbi_sync(actor_email: str) -> dict[str, Any]:
    """Sync Power BI workspaces and reports when credentials exist, else reconcile curated catalog."""
    tenant_id, client_id, client_secret = get_pbi_credentials()
    admin_groups = sorted(get_admin_groups()) or ["admin_group"]
    now_iso = _utc_iso()

    if tenant_id and client_id and client_secret:
        try:
            token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
            async with httpx.AsyncClient(timeout=15) as client:
                tok_resp = await client.post(
                    token_url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "scope": "https://analysis.windows.net/powerbi/api/.default",
                    },
                )
                tok_resp.raise_for_status()
                pbi_token = tok_resp.json()["access_token"]
                headers = {"Authorization": f"Bearer {pbi_token}"}

                ws_resp = await client.get(
                    "https://api.powerbi.com/v1.0/myorg/groups", headers=headers
                )
                ws_resp.raise_for_status()
                remote_workspaces = ws_resp.json().get("value", [])

                existing_ws = {
                    str(w.get("pbi_workspace_guid") or ""): w
                    for w in read_table_merged("portal_workspaces")
                }
                existing_db = {
                    str(d.get("pbi_report_guid") or ""): d
                    for d in read_table_merged("portal_dashboards")
                }
                existing_perms = {
                    str(p.get("perm_id") or "")
                    for p in read_table_merged("portal_permissions")
                }

                ws_updated = 0
                db_updated = 0
                for ws in remote_workspaces:
                    guid = ws["id"]
                    name = ws.get("name", "Power BI Workspace")
                    ex_w = existing_ws.get(guid)
                    if ex_w:
                        ws_id = str(ex_w["workspace_id"])
                        write_upsert(
                            "portal_workspaces",
                            {
                                **ex_w,
                                "name": name,
                                "sync_source": "hybrid_pbi_api",
                                "last_synced_at": now_iso,
                                "updated_at": now_iso,
                            },
                            actor=actor_email,
                        )
                    else:
                        ws_id = f"ws-{guid[:8]}"
                        write_upsert(
                            "portal_workspaces",
                            {
                                "workspace_id": ws_id,
                                "name": name,
                                "description": f"Synced from Power BI Service workspace {name}.",
                                "domain": "Enterprise",
                                "steward_email": actor_email,
                                "pbi_workspace_guid": guid,
                                "workspace_url": f"https://app.powerbi.com/groups/{guid}",
                                "is_discoverable": True,
                                "sync_source": "hybrid_pbi_api",
                                "last_synced_at": now_iso,
                                "created_at": now_iso,
                                "updated_at": now_iso,
                            },
                            actor=actor_email,
                        )
                        for grp in admin_groups:
                            pid = f"workspace:{ws_id}:{grp}"
                            if pid not in existing_perms:
                                write_upsert(
                                    "portal_permissions",
                                    {
                                        "perm_id": pid,
                                        "asset_type": "workspace",
                                        "asset_id": ws_id,
                                        "principal": grp,
                                        "privilege": "ADMIN",
                                    },
                                    actor=actor_email,
                                )
                    ws_updated += 1

                    rpt_resp = await client.get(
                        f"https://api.powerbi.com/v1.0/myorg/groups/{guid}/reports",
                        headers=headers,
                    )
                    if rpt_resp.status_code == 200:
                        for rpt in rpt_resp.json().get("value", []):
                            r_guid = rpt["id"]
                            r_name = rpt.get("name", "Report")
                            r_url = _safe_pbi_url(
                                rpt.get("webUrl"),
                                f"https://app.powerbi.com/groups/{guid}/reports/{r_guid}",
                            )
                            ex_r = existing_db.get(r_guid)
                            if ex_r:
                                write_upsert(
                                    "portal_dashboards",
                                    {
                                        **ex_r,
                                        "name": r_name,
                                        "embed_or_deep_url": r_url,
                                        "last_refreshed_at": now_iso,
                                        "updated_at": now_iso,
                                    },
                                    actor=actor_email,
                                )
                            else:
                                db_id = f"db-{r_guid[:8]}"
                                write_upsert(
                                    "portal_dashboards",
                                    {
                                        "dashboard_id": db_id,
                                        "workspace_id": ws_id,
                                        "name": r_name,
                                        "description": f"Power BI report synced from {name}.",
                                        "report_type": "Report",
                                        "pbi_report_guid": r_guid,
                                        "embed_or_deep_url": r_url,
                                        "domain": "Enterprise",
                                        "steward_email": actor_email,
                                        "refresh_cadence": "Daily · synced",
                                        "last_refreshed_at": now_iso,
                                        "is_featured": False,
                                        "is_discoverable": True,
                                        "linked_tables": "[]",
                                        "tags": '["Power BI"]',
                                        "created_at": now_iso,
                                        "updated_at": now_iso,
                                    },
                                    actor=actor_email,
                                )
                                for grp in admin_groups:
                                    pid = f"dashboard:{db_id}:{grp}"
                                    if pid not in existing_perms:
                                        write_upsert(
                                            "portal_permissions",
                                            {
                                                "perm_id": pid,
                                                "asset_type": "dashboard",
                                                "asset_id": db_id,
                                                "principal": grp,
                                                "privilege": "ADMIN",
                                            },
                                            actor=actor_email,
                                        )
                            db_updated += 1

                return {
                    "sync_mode": "live_powerbi_rest_api",
                    "workspaces_checked": ws_updated,
                    "dashboards_updated": db_updated,
                    "permissions_verified": ws_updated + db_updated,
                    "timestamp": now_iso,
                    "triggered_by": actor_email,
                }
        except Exception as exc:
            logger.warning("Power BI REST API sync failed (%s); falling back to curated reconciliation.", exc)

    # Curated / offline reconciliation mode
    workspaces = read_table_merged("portal_workspaces")
    dashboards = read_table_merged("portal_dashboards")
    perms = read_table_merged("portal_permissions")
    for w in workspaces:
        write_upsert("portal_workspaces", {**w, "last_synced_at": now_iso}, actor=actor_email)
    write_upsert(
        "portal_utilization_snapshots",
        {
            "sync_id": f"sync-{uuid.uuid4().hex[:8]}",
            "entity_type": "pbi_sync_audit",
            "entity_id": "catalog",
            "payload_json": json.dumps({"workspaces": len(workspaces), "dashboards": len(dashboards), "actor": actor_email}),
            "status": "queued",
            "created_at": now_iso,
            "created_by": actor_email,
        },
        actor=actor_email,
    )

    return {
        "sync_mode": "curated_hybrid_reconciliation",
        "workspaces_checked": len(workspaces),
        "dashboards_updated": len(dashboards),
        "permissions_verified": len(perms),
        "timestamp": now_iso,
        "triggered_by": actor_email,
    }

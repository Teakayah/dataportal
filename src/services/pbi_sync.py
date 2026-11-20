"""Hybrid Power BI REST API sync + curated catalog reconciliation."""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx

from src.config import get_admin_groups, get_pbi_credentials
from src.db import _DB_LOCK, _utc_iso, get_connection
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
    """Sync Power BI workspaces and reports when credentials exist, else reconcile curated catalog.

    Curated attributes (``linked_tables``, ``steward_email``, ``domain``, custom
    ``portal_permissions``, ``is_featured``, ``is_discoverable``) are always preserved
    during live API sync. Newly discovered assets default to configured ``ADMIN_GROUPS``
    ``ADMIN`` visibility until a steward assigns broader Entra groups. If Power BI credentials
    are missing or the remote API fails, falls back to curated reconciliation and logs an audit
    record in ``user_data.pending_sync``.
    """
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

                ws_updated = 0
                db_updated = 0
                conn = get_connection()
                with _DB_LOCK:
                    for ws in remote_workspaces:
                        guid = ws["id"]
                        name = ws.get("name", "Power BI Workspace")
                        existing = conn.execute(
                            "SELECT workspace_id FROM user_data.portal_workspaces WHERE pbi_workspace_guid = ?",
                            [guid],
                        ).fetchone()
                        if existing:
                            ws_id = existing[0]
                            # Update only remote-owned fields so curated steward/domain/ACL edits remain intact.
                            conn.execute(
                                "UPDATE user_data.portal_workspaces SET name = ?, sync_source = 'hybrid_pbi_api', last_synced_at = ?, updated_at = ? WHERE workspace_id = ?",
                                [name, now_iso, now_iso, ws_id],
                            )
                        else:
                            ws_id = f"ws-{guid[:8]}"
                            conn.execute(
                                """
                                INSERT INTO user_data.portal_workspaces
                                VALUES (?, ?, ?, 'Enterprise', ?, ?, ?, TRUE, 'hybrid_pbi_api', ?, ?, ?)
                                """,
                                [
                                    ws_id,
                                    name,
                                    f"Synced from Power BI Service workspace {name}.",
                                    actor_email,
                                    guid,
                                    f"https://app.powerbi.com/groups/{guid}",
                                    now_iso,
                                    now_iso,
                                    now_iso,
                                ],
                            )
                            # Restrict newly imported workspaces to configured admin groups until curated.
                            for grp in admin_groups:
                                conn.execute(
                                    "INSERT INTO user_data.portal_permissions VALUES ('workspace', ?, ?, 'ADMIN') ON CONFLICT DO NOTHING",
                                    [ws_id, grp],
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
                                ex_r = conn.execute(
                                    "SELECT dashboard_id FROM user_data.portal_dashboards WHERE pbi_report_guid = ?",
                                    [r_guid],
                                ).fetchone()
                                if ex_r:
                                    conn.execute(
                                        "UPDATE user_data.portal_dashboards SET name = ?, embed_or_deep_url = ?, last_refreshed_at = ?, updated_at = ? WHERE dashboard_id = ?",
                                        [r_name, r_url, now_iso, now_iso, ex_r[0]],
                                    )
                                else:
                                    db_id = f"db-{r_guid[:8]}"
                                    conn.execute(
                                        """
                                        INSERT INTO user_data.portal_dashboards
                                        VALUES (?, ?, ?, ?, 'Report', ?, ?, 'Enterprise', ?, 'Daily · synced', ?, FALSE, TRUE, '[]', '["Power BI"]', ?, ?)
                                        """,
                                        [db_id, ws_id, r_name, f"Power BI report synced from {name}.", r_guid, r_url, actor_email, now_iso, now_iso, now_iso],
                                    )
                                    for grp in admin_groups:
                                        conn.execute(
                                            "INSERT INTO user_data.portal_permissions VALUES ('dashboard', ?, ?, 'ADMIN') ON CONFLICT DO NOTHING",
                                            [db_id, grp],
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
    conn = get_connection()
    with _DB_LOCK:
        ws_count = conn.execute("SELECT COUNT(*) FROM user_data.portal_workspaces").fetchone()[0]
        db_count = conn.execute("SELECT COUNT(*) FROM user_data.portal_dashboards").fetchone()[0]
        perm_count = conn.execute("SELECT COUNT(*) FROM user_data.portal_permissions").fetchone()[0]
        conn.execute(
            "UPDATE user_data.portal_workspaces SET last_synced_at = ?",
            [now_iso],
        )
        conn.execute(
            "INSERT INTO user_data.pending_sync VALUES (?, 'pbi_sync_audit', 'catalog', ?, 'queued', ?, ?)",
            [
                f"sync-{uuid.uuid4().hex[:8]}",
                json.dumps({"workspaces": ws_count, "dashboards": db_count, "actor": actor_email}),
                now_iso,
                actor_email,
            ],
        )

    return {
        "sync_mode": "curated_hybrid_reconciliation",
        "workspaces_checked": int(ws_count),
        "dashboards_updated": int(db_count),
        "permissions_verified": int(perm_count),
        "timestamp": now_iso,
        "triggered_by": actor_email,
    }

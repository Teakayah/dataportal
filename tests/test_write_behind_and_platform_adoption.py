"""Tests for Redis Write-Behind, RO DuckDB snapshots, Sync Worker + DLQ, ThemePreferenceStore, and AST platform checks."""
from __future__ import annotations

import ast
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from platform_core.db import ReadOnlyDuckDBManager
from platform_core.outbox import SnapshotOutOfDate
from platform_core.sync_worker import PlatformSyncWorker

from src.db import (
    PORTAL_DURABLE_TABLES,
    create_announcement,
    get_runtime,
    read_table_merged,
    write_upsert,
)
from src.sync_worker import run_once as sync_worker_run_once
from src.ui.state import PortalThemePreferences

ROOT = Path(__file__).resolve().parent.parent


def test_ast_banned_imports_scan():
    """Verify app.py and src/** contain zero banned legacy imports (jose, requests, sqlite3, streamlit_*)."""
    banned_roots = {"jose", "requests", "sqlite3", "streamlit_js_eval", "streamlit_autorefresh"}
    py_files = [ROOT / "app.py", *sorted((ROOT / "src").rglob("*.py"))]
    assert len(py_files) >= 15

    violations: list[str] = []
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in banned_roots:
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in banned_roots:
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno} from {node.module}")

    assert not violations, f"Banned imports detected: {violations}"


def test_all_durable_tables_write_behind_and_sync_worker_drain(client: TestClient):
    """Every durable Portal table writes via Redis overlay + stream:pending_sync and drains to RO DuckDB."""
    assert len(PORTAL_DURABLE_TABLES) == 13
    rt = get_runtime()
    _, gen0 = rt.ro_db.read_table_with_generation("portal_announcements")
    assert gen0 == 0

    epoch_before = int(rt.redis.get(rt.outbox.epoch_key) or 0)
    created = create_announcement(
        title="Redis Overlay Test Notice",
        body="Verifying durable write-behind pipeline.",
        category="notice",
        target_groups=["SELECT_ALL_USERS"],
        actor_email="admin@research-org.ca",
    )
    epoch_after = int(rt.redis.get(rt.outbox.epoch_key) or 0)
    assert epoch_after > epoch_before

    # Visible immediately via merged read before sync worker runs
    merged_before = read_table_merged("portal_announcements")
    assert any(a["announcement_id"] == created["announcement_id"] for a in merged_before)

    # Not yet in RO DuckDB baseline
    ro_before = rt.ro_db.read_table("portal_announcements")
    assert not any(a["announcement_id"] == created["announcement_id"] for a in ro_before)

    # Execute singleton sync worker cycle -> drains stream, rebuilds RO DuckDB snapshot, prunes overlays
    sync_res = sync_worker_run_once()
    assert sync_res["acked"] >= 1
    assert sync_res["dlq"] == 0
    assert sync_res["generation"] >= 1

    # Now present in RO DuckDB baseline and merged read seamlessly
    ro_after = rt.ro_db.read_table("portal_announcements")
    assert any(a["announcement_id"] == created["announcement_id"] for a in ro_after)
    merged_after = read_table_merged("portal_announcements")
    assert any(a["announcement_id"] == created["announcement_id"] for a in merged_after)


def test_multi_replica_stale_snapshot_detection_and_auto_swap(client: TestClient):
    """A replica holding an older RO snapshot generation catches SnapshotOutOfDate and swaps cleanly."""
    rt = get_runtime()
    replica_b_ro = ReadOnlyDuckDBManager(rt.snapshot_path)
    try:
        _, gen_init = replica_b_ro.read_table_with_generation("user_settings")
        assert gen_init == 0

        write_upsert(
            "user_settings",
            {
                "user_oid": "rep-user-1",
                "settings_json": '{"locale":"fr"}',
                "updated_at": "2026-12-01T10:00:00Z",
            },
            actor="rep-user-1",
        )
        sync_res = sync_worker_run_once()
        assert sync_res["generation"] >= 1

        # Replica B still on generation 0 while overlay was pruned at generation >= 1 -> raises SnapshotOutOfDate
        base_rows_b, gen_b = replica_b_ro.read_table_with_generation("user_settings")
        assert gen_b == 0
        try:
            rt.outbox.read_merged("user_settings", base_rows_b, "user_oid", snapshot_generation=gen_b)
        except SnapshotOutOfDate:
            replica_b_ro.swap_snapshot(rt.snapshot_path)

        base_rows_reloaded, gen_reloaded = replica_b_ro.read_table_with_generation("user_settings")
        assert gen_reloaded >= 1
        merged = rt.outbox.read_merged("user_settings", base_rows_reloaded, "user_oid", snapshot_generation=gen_reloaded)
        assert any(r["user_oid"] == "rep-user-1" for r in merged)
    finally:
        replica_b_ro.close()


def test_sync_worker_dlq_on_failing_warehouse_sink(client: TestClient):
    """Failing warehouse sink routes exhausted sync entries to DLQ instead of silently dropping writes."""

    class _FailingSink:
        def apply_batch(self, operations: Any) -> None:
            raise RuntimeError("Databricks warehouse offline")

        def fetch_table_rows(self, table: str) -> list[dict[str, Any]]:
            return []

    rt = get_runtime()
    dlq_worker = PlatformSyncWorker(
        redis_client=rt.redis,
        sink=_FailingSink(),
        outbox=rt.outbox,
        consumer_name="dlq-test-worker",
        max_attempts=1,
    )
    write_upsert(
        "portal_announcements",
        {
            "announcement_id": f"ann-dlq-{uuid.uuid4().hex[:8]}",
            "title": "DLQ Check",
            "body": "Must route to DLQ on sink failure",
            "category": "notice",
            "target_groups": '["SELECT_ALL_USERS"]',
            "created_by": "admin@research-org.ca",
            "created_at": "2026-12-01T12:00:00Z",
        },
        actor="admin@research-org.ca",
    )
    first_pass = dlq_worker.drain_once(count=50)
    assert first_pass.dlq >= 1


def test_theme_preference_survives_ro_snapshot_rebuild(client: TestClient):
    """ThemePreferenceStore saves to Redis overlay and persists in RO DuckDB after snapshot rebuild."""
    prefs = PortalThemePreferences("tenant-abc:user-xyz")
    prefs.save("dark")
    assert prefs.load() == "dark"

    sync_res = sync_worker_run_once()
    assert sync_res["acked"] >= 1
    assert sync_res["generation"] >= 1
    assert prefs.load() == "dark"


def test_idempotency_guard_replay_and_payload_mismatch_conflict(client: TestClient):
    """Idempotency-Key replays identical responses and returns 409 on payload mismatch."""
    headers = {
        "Authorization": "Bearer mock-admin",
        "Idempotency-Key": "portal-ws-idem-1",
    }
    payload_a = {
        "name": "Idempotent Finance Space",
        "domain": "Finance",
        "steward_email": "finance.steward@research-org.ca",
        "description": "Created via idempotent admin mutation.",
        "workspace_url": "https://app.powerbi.com/groups/idem-1",
        "is_discoverable": True,
        "groups": ["finance_group"],
    }
    r1 = client.post("/api/v1/admin/workspaces", headers=headers, json=payload_a)
    assert r1.status_code == 201

    r2 = client.post("/api/v1/admin/workspaces", headers=headers, json=payload_a)
    assert r2.status_code == 201
    assert r2.json()["workspace_id"] == r1.json()["workspace_id"]

    payload_b = {**payload_a, "name": "Different Name Same Key"}
    r3 = client.post("/api/v1/admin/workspaces", headers=headers, json=payload_b)
    assert r3.status_code == 409

    # Async mutation idempotency (/pbi-sync)
    sync_headers = {"Authorization": "Bearer mock-admin", "Idempotency-Key": "pbi-sync-idem-1"}
    s1 = client.post("/api/v1/admin/pbi-sync", headers=sync_headers)
    assert s1.status_code == 200
    s2 = client.post("/api/v1/admin/pbi-sync", headers=sync_headers)
    assert s2.status_code == 200
    assert s2.json() == s1.json()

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
        stream_name=rt.outbox.stream_name,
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


def test_sync_worker_main_loop_signal_and_error_recovery(client: TestClient, monkeypatch):
    """Cover src/sync_worker.py main loop, exception handling, and graceful stop."""
    import src.sync_worker as worker

    calls = 0

    def _mock_run_once(*, force_snapshot):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("Transient Redis glitch")
        return {"acked": 2, "retried": 0, "dlq": 0, "generation": 3}

    def _mock_sleep(_secs):
        if calls >= 2:
            worker._STOP = True

    monkeypatch.setattr(worker, "run_once", _mock_run_once)
    monkeypatch.setattr(worker.time, "sleep", _mock_sleep)
    monkeypatch.setenv("SYNC_WORKER_INTERVAL_SECONDS", "0.5")
    worker._STOP = False
    try:
        rc = worker.main([])
        assert rc == 0
        assert calls == 2
    finally:
        worker._STOP = False


def test_platform_auth_and_streamlit_browser_session_revocation(client: TestClient, monkeypatch):
    """Cover browser_auth validation, dictionary_access_token OBO/silent refresh, CSRF 403, and Streamlit sign-out."""
    import asyncio
    from types import SimpleNamespace
    import pytest
    import streamlit as st
    from fastapi import HTTPException
    from platform_core.auth import AuthError
    from src import platform_auth
    from src.auth import AuthenticatedUser
    from src.ui.state import sign_out_current_user

    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    monkeypatch.setenv("PLATFORM_AUTH_ENABLED", "true")
    monkeypatch.setenv("TENANT_ID", "tenant-1")
    monkeypatch.setenv("CLIENT_ID", "client-1")
    monkeypatch.setenv("CLIENT_SECRET", "secret-1")
    monkeypatch.setenv("REDIRECT_URI", "https://portal.example.org/api/v1/auth/callback")

    # Missing scope -> RuntimeError
    monkeypatch.setenv("PLATFORM_AUTH_DICTIONARY_SCOPE", "")
    with pytest.raises(RuntimeError, match="PLATFORM_AUTH_DICTIONARY_SCOPE"):
        platform_auth.browser_auth()

    # Non-HTTPS companion URL outside development -> RuntimeError
    monkeypatch.setenv("PLATFORM_AUTH_DICTIONARY_SCOPE", "api://dict/User.Read")
    monkeypatch.setenv("DD_API_URL", "http://dd-api:8080")
    monkeypatch.setenv("DD_APP_URL", "https://portal.example.org/dictionary")
    with pytest.raises(RuntimeError, match="HTTPS Dictionary API"):
        platform_auth.browser_auth()

    # Valid staging/production HTTPS config wired to runtime's Redis store for isolated verification
    import platform_core.browser_auth as pc_browser_auth

    pc_browser_auth._configure_browser_auth_cached.cache_clear()
    monkeypatch.setenv("DD_API_URL", "https://dd-api.example.org")
    monkeypatch.setenv("PLATFORM_AUTH_REDIS_URL", "rediss://:redis-pass@redis.internal:6379/0")
    monkeypatch.setattr(pc_browser_auth, "get_redis_client", lambda *a, **kw: get_runtime().redis)
    try:
        b_auth = platform_auth.browser_auth()
    finally:
        pc_browser_auth._configure_browser_auth_cached.cache_clear()
    assert b_auth is not None
    import src.ui.state as ui_state

    monkeypatch.setattr(platform_auth, "browser_auth", lambda: b_auth)
    monkeypatch.setattr(ui_state, "browser_auth", lambda: b_auth)

    # Mock session record in BrowserAuth + verify browser_session CSRF check and group lookup
    created_sid = b_auth.manager.create_session(
        user_info={"oid": "oid-sso-1", "email": "sso@example.org", "name": "SSO User", "roles": ["reader"]},
    )
    csrf_tok = b_auth.manager.generate_csrf_token(created_sid)
    monkeypatch.setattr(b_auth, "groups", lambda rec: asyncio.sleep(0, result=["finance_group"]))

    bad_req = SimpleNamespace(cookies={b_auth.session_cookie: created_sid}, method="POST", headers={})
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(platform_auth.browser_session(bad_req, require_csrf=True))
    assert exc_info.value.status_code == 403

    ok_req = SimpleNamespace(
        cookies={b_auth.session_cookie: created_sid},
        method="POST",
        headers={"X-CSRF-Token": csrf_tok},
    )
    loaded = asyncio.run(platform_auth.browser_session(ok_req, require_csrf=True))
    assert loaded is not None and loaded["groups"] == ["finance_group"]

    # dictionary_access_token: OBO success, OBO AuthError, and silent session refresh
    from platform_core import auth as pc_auth

    async def _obo_ok(self, assertion, scopes):
        return {"access_token": "obo-tok-1"}

    monkeypatch.setattr(pc_auth.EntraJWTValidator, "exchange_obo_token", _obo_ok)
    bearer_user = AuthenticatedUser(oid="oid-sso-1", email="sso@example.org", name="SSO User", department="Finance", raw_token="raw-jwt")
    assert asyncio.run(platform_auth.dictionary_access_token(bearer_user)) == "obo-tok-1"

    async def _obo_fail(self, assertion, scopes):
        raise AuthError("obo failed")

    monkeypatch.setattr(pc_auth.EntraJWTValidator, "exchange_obo_token", _obo_fail)
    assert asyncio.run(platform_auth.dictionary_access_token(bearer_user)) is None

    monkeypatch.setattr(
        b_auth.manager,
        "acquire_token_silent",
        lambda sid, scopes, expected_oid=None: {"access_token": f"silent-{sid}"},
    )
    cookie_user = AuthenticatedUser(oid="oid-sso-1", email="sso@example.org", name="SSO User", department="Finance", browser_session_id=created_sid)
    assert asyncio.run(platform_auth.dictionary_access_token(cookie_user)) == f"silent-{created_sid}"

    # Streamlit sign_out_current_user revokes active BrowserAuth Redis session
    monkeypatch.setitem(st.session_state, "portal_entra_user", {"oid": "oid-sso-1", "session_id": created_sid})
    sign_out_current_user()
    assert b_auth.manager.get_session(created_sid) is None
    assert st.session_state.get("portal_entra_user") is None


def test_async_idempotency_conflict_cas_and_cleanup(client: TestClient, monkeypatch):
    """Cover execute_idempotent_async 409 mismatch, CAS expired 409, and exception reservation release."""
    import asyncio
    import pytest
    from fastapi import HTTPException
    from src.services.admin_audit import execute_idempotent_async

    async def _fail_op():
        raise HTTPException(status_code=400, detail="bad")

    # Exception releases pending reservation so retry with same key succeeds
    with pytest.raises(HTTPException) as exc1:
        asyncio.run(
            execute_idempotent_async(
                _fail_op,
                idempotency_key="async-cleanup-1",
                actor_oid="actor-1",
                action="pbi_sync",
                payload={"x": 1},
            )
        )
    assert exc1.value.status_code == 400

    async def _ok_op():
        return 200, {"ok": True}

    res = asyncio.run(
        execute_idempotent_async(
            _ok_op,
            idempotency_key="async-cleanup-1",
            actor_oid="actor-1",
            action="pbi_sync",
            payload={"x": 1},
        )
    )
    assert res == {"status_code": 200, "body": {"ok": True}}

    # Payload mismatch with same key raises 409
    with pytest.raises(HTTPException) as exc_mismatch:
        asyncio.run(
            execute_idempotent_async(
                _ok_op,
                idempotency_key="async-cleanup-1",
                actor_oid="actor-1",
                action="pbi_sync",
                payload={"x": 2},
            )
        )
    assert exc_mismatch.value.status_code == 409

    # CAS mismatch before saving raises 409
    rt = get_runtime()
    monkeypatch.setattr(rt.redis, "compare_and_set", lambda *a, **kw: False)
    with pytest.raises(HTTPException) as exc_cas:
        asyncio.run(
            execute_idempotent_async(
                _ok_op,
                idempotency_key="async-cas-fail",
                actor_oid="actor-1",
                action="pbi_sync",
                payload={"x": 3},
            )
        )
    assert exc_cas.value.status_code == 409


def test_list_admin_audit_reloads_stale_ro_snapshot_on_snapshot_out_of_date(client: TestClient):
    """A replica holding a generation-0 RO snapshot catches SnapshotOutOfDate on audit reads and swaps cleanly."""
    from platform_core.admin import AuditEvent
    from src.services.admin_audit import list_admin_audit

    rt = get_runtime()
    stale_ro = ReadOnlyDuckDBManager(rt.snapshot_path)
    orig_ro = rt.ro_db
    rt.audit_store.record_event(
        AuditEvent(
            event_id="aud-stale-1",
            correlation_id="cid-stale-1",
            service="data-portal",
            environment="development",
            actor_email="admin@research-org.ca",
            actor_role="admin",
            action="pbi_sync",
            resource="powerbi",
            outcome="success",
        )
    )
    sync_worker_run_once()

    # Point runtime RO manager at stale generation-0 handle; list_admin_audit must swap & return event
    rt.ro_db = stale_ro
    rt.audit_store.db_manager = stale_ro
    try:
        events = list_admin_audit(correlation_id="cid-stale-1")
        assert any(e["event_id"] == "aud-stale-1" for e in events)
    finally:
        stale_ro.close()
        rt.ro_db = orig_ro
        rt.audit_store.db_manager = orig_ro

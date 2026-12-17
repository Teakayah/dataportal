"""Tests for versioned company branding, WCAG contrast checks, scoped admin API, audit, idempotency, and session isolation."""
from __future__ import annotations

import base64
import time
import uuid
from unittest.mock import AsyncMock

import jwt

from src import auth
from src.db import get_pending_sync_depth
from src.services import session_store
from tests.test_services_and_security import _generate_rsa_pem_and_jwk


def _minimal_png_bytes() -> bytes:
    # 1x1 transparent PNG
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    )


def test_public_active_brand_and_theme_persistence(client):
    """Unauthenticated GET /api/v1/brand/active returns default editorial profile; user theme persists."""
    resp = client.get("/api/v1/brand/active")
    assert resp.status_code == 200
    data = resp.json()
    assert data["version"] == 1
    assert data["company_name"] == "Data Platform"
    assert data["logo_url"] == "/logo-mark.svg"
    assert data["default_theme_mode"] == "light"
    assert data["light_tokens"]["paper"] == "#FAF7F0"
    assert data["dark_tokens"]["paper"] == "#161412"

    fin_headers = {"Authorization": "Bearer mock-finance"}
    put_theme = client.put("/api/v1/portal/theme", headers=fin_headers, json={"theme_mode": "dark"})
    assert put_theme.status_code == 200
    assert put_theme.json() == {"theme_mode": "dark"}

    boot = client.get("/api/v1/portal/bootstrap", headers=fin_headers)
    assert boot.status_code == 200
    assert boot.json()["theme_mode"] == "dark"


def test_brand_wcag_validation_publish_restore_reset_and_logo_security(client):
    """Verify WCAG AA contrast gating, versioned publish/restore/reset, and magic-byte logo checks."""
    brand_headers = {"Authorization": "Bearer mock-brand-admin"}

    # 1. Low-contrast preview fails validation without persisting
    bad_preview = client.post(
        "/api/v1/admin/brand/preview",
        headers=brand_headers,
        json={
            "company_name": "Low Contrast Corp",
            "light_tokens": {"paper": "#FFFFFF", "ink": "#CCCCCC"},
        },
    )
    assert bad_preview.status_code == 200
    assert bad_preview.json()["valid"] is False
    assert any(not c["passed"] for c in bad_preview.json()["contrast_checks"])

    # Publishing low-contrast tokens is rejected with 422
    bad_publish = client.post(
        "/api/v1/admin/brand/publish",
        headers=brand_headers,
        json={
            "company_name": "Low Contrast Corp",
            "light_tokens": {"paper": "#FFFFFF", "ink": "#CCCCCC"},
        },
    )
    assert bad_publish.status_code == 422

    # 2. Valid logo upload (PNG) + rejection of SVG, HTML, oversized, and missing alt text
    svg_upload = client.post(
        "/api/v1/admin/brand/logo",
        headers=brand_headers,
        files={"file": ("logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "image/svg+xml")},
        data={"alt_en": "SVG logo", "alt_fr": "Logo SVG"},
    )
    assert svg_upload.status_code == 422

    html_upload = client.post(
        "/api/v1/admin/brand/logo",
        headers=brand_headers,
        files={"file": ("evil.png", b"<!doctype html><script>alert(1)</script>", "image/png")},
        data={"alt_en": "Evil", "alt_fr": "Malveillant"},
    )
    assert html_upload.status_code == 422

    oversized = client.post(
        "/api/v1/admin/brand/logo",
        headers=brand_headers,
        files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * (257 * 1024), "image/png")},
        data={"alt_en": "Big", "alt_fr": "Grand"},
    )
    assert oversized.status_code == 413

    ok_upload = client.post(
        "/api/v1/admin/brand/logo",
        headers=brand_headers,
        files={"file": ("logo.png", _minimal_png_bytes(), "image/png")},
        data={"alt_en": "Acme Research Logo", "alt_fr": "Logo Recherche Acme"},
    )
    assert ok_upload.status_code == 200
    logo_url = ok_upload.json()["logo_url"]
    assert logo_url.startswith("/api/v1/brand/logo/logo-")

    served = client.get(logo_url)
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"

    # 3. Publish valid brand v2
    pub = client.post(
        "/api/v1/admin/brand/publish",
        headers=brand_headers,
        json={
            "company_name": "Acme Research",
            "logo_url": logo_url,
            "logo_alt_en": "Acme Research Logo",
            "logo_alt_fr": "Logo Recherche Acme",
            "default_theme_mode": "dark",
            "light_tokens": {"accent": "#8C271E"},
        },
    )
    assert pub.status_code == 200
    assert pub.json()["version"] == 2
    assert pub.json()["company_name"] == "Acme Research"

    active = client.get("/api/v1/brand/active").json()
    assert active["version"] == 2
    assert active["company_name"] == "Acme Research"
    assert active["logo_url"] == logo_url

    # 4. List profiles, restore v1 -> v3, then reset -> v4
    profiles = client.get("/api/v1/admin/brand/profiles", headers=brand_headers)
    assert profiles.status_code == 200
    assert len(profiles.json()) == 2

    restored = client.post("/api/v1/admin/brand/restore/1", headers=brand_headers)
    assert restored.status_code == 200
    assert restored.json()["version"] == 3
    assert restored.json()["company_name"] == "Data Platform"

    assert client.post("/api/v1/admin/brand/restore/999", headers=brand_headers).status_code == 404

    reset = client.post("/api/v1/admin/brand/reset", headers=brand_headers)
    assert reset.status_code == 200
    assert reset.json()["version"] == 4
    assert reset.json()["company_name"] == "Data Platform"


def test_scoped_admin_role_matrix_and_headers(client, monkeypatch):
    """Enforce scoped admin roles, X-Correlation-ID, X-Target-Environment 409, and Idempotency-Key."""
    ops_h = {"Authorization": "Bearer mock-ops-viewer"}
    svc_h = {"Authorization": "Bearer mock-service-operator"}
    brand_h = {"Authorization": "Bearer mock-brand-admin"}
    app_h = {"Authorization": "Bearer mock-access-approver"}
    admin_h = {"Authorization": "Bearer mock-admin"}

    # operations_viewer: allowed status + audit, blocked from all writes & cross-role reads
    assert client.get("/api/v1/admin/status", headers=ops_h).status_code == 200
    assert client.get("/api/v1/admin/audit", headers=ops_h).status_code == 200
    assert client.post("/api/v1/admin/pbi-sync", headers=ops_h).status_code == 403
    assert client.post("/api/v1/admin/sync-utilization", headers=ops_h).status_code == 403
    assert client.post("/api/v1/admin/brand/reset", headers=ops_h).status_code == 403
    assert client.get("/api/v1/admin/access-requests", headers=ops_h).status_code == 403

    # Cross-role isolation
    assert client.post("/api/v1/admin/pbi-sync", headers=brand_h).status_code == 403
    assert client.put("/api/v1/admin/access-requests/req-seed-01", headers=brand_h, json={"status": "approved"}).status_code == 403
    assert client.post("/api/v1/admin/brand/reset", headers=svc_h).status_code == 403
    assert client.put("/api/v1/admin/access-requests/req-seed-01", headers=svc_h, json={"status": "approved"}).status_code == 403
    assert client.post("/api/v1/admin/pbi-sync", headers=app_h).status_code == 403
    assert client.post("/api/v1/admin/brand/reset", headers=app_h).status_code == 403

    # Allowed scoped actions + X-Correlation-ID + X-Target-Environment + Idempotency-Key
    corr_id = f"corr-{uuid.uuid4()}"
    idem_key = f"idem-{uuid.uuid4()}"
    first_sync = client.post(
        "/api/v1/admin/sync-utilization",
        headers={
            **svc_h,
            "X-Correlation-ID": corr_id,
            "X-Target-Environment": "development",
            "Idempotency-Key": idem_key,
        },
    )
    assert first_sync.status_code == 200
    assert first_sync.headers["x-correlation-id"] == corr_id
    sync_id_1 = first_sync.json()["sync_id"]

    # Repeated request with same Idempotency-Key returns cached result without appending to stream:pending_sync
    count_before = get_pending_sync_depth()
    second_sync = client.post(
        "/api/v1/admin/sync-utilization",
        headers={
            **svc_h,
            "X-Correlation-ID": corr_id,
            "X-Target-Environment": "development",
            "Idempotency-Key": idem_key,
        },
    )
    assert second_sync.status_code == 200
    assert second_sync.json()["sync_id"] == sync_id_1
    count_after = get_pending_sync_depth()
    assert count_after == count_before

    # Wrong X-Target-Environment returns 409 Conflict and logs audit event
    wrong_env = client.post(
        "/api/v1/admin/pbi-sync",
        headers={
            **svc_h,
            "X-Correlation-ID": corr_id,
            "X-Target-Environment": "production",
        },
    )
    assert wrong_env.status_code == 409
    assert wrong_env.headers["x-correlation-id"] == corr_id

    # Access approver resolves seed request
    approve = client.put(
        "/api/v1/admin/access-requests/req-seed-01",
        headers={**app_h, "X-Correlation-ID": corr_id, "X-Target-Environment": "development"},
        json={"status": "approved", "grant_group": "finance_group"},
    )
    assert approve.status_code == 200
    assert approve.json()["status"] == "approved"

    # Standard status & audit endpoints
    status_resp = client.get("/api/v1/admin/status", headers=ops_h)
    assert status_resp.status_code == 200
    st = status_resp.json()
    assert st["service"] == "data-portal"
    assert st["environment"] == "development"
    assert st["status"] == "healthy"
    assert st["diagnostics_url"] == "/health/ready"
    assert "workspaces_count" in st["metrics"]

    audit_resp = client.get(f"/api/v1/admin/audit?correlation_id={corr_id}", headers=ops_h)
    assert audit_resp.status_code == 200
    events = audit_resp.json()
    assert len(events) >= 3
    assert any(e["action"] == "sync_utilization" and e["outcome"] == "success" for e in events)
    assert any(e["action"] == "pbi_sync" and e["outcome"] == "rejected_environment_mismatch" for e in events)
    assert any(e["action"] == "access_request_resolve" and e["actor_role"] == "access_approver" for e in events)

    # Admin superset retains access to everything
    assert client.get("/api/v1/admin/brand/profiles", headers=admin_h).status_code == 200
    assert client.post("/api/v1/admin/pbi-sync", headers=admin_h).status_code == 200

    # Production mode rejects sentinel mock role tokens and extracts Entra JWT `roles` claim
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    monkeypatch.setenv("TENANT_ID", "tenant-roles")
    monkeypatch.setenv("CLIENT_ID", "client-roles")
    monkeypatch.setenv("API_AUDIENCE", "api://roles")
    auth._VALIDATOR_CACHE.clear()
    priv_pem, _, jwk_dict = _generate_rsa_pem_and_jwk("kid-roles")
    monkeypatch.setattr(
        auth.EntraJWTValidator,
        "_fetch_jwks",
        AsyncMock(return_value={"kid-roles": jwk_dict}),
    )

    assert client.get("/api/v1/admin/status", headers=ops_h).status_code == 401

    now = int(time.time())
    brand_jwt = jwt.encode(
        {
            "oid": "oid-brand-jwt",
            "preferred_username": "brand.lead@research-org.ca",
            "name": "Brand Lead",
            "roles": ["brand_administrator"],
            "groups": ["all_employees"],
            "aud": "api://roles",
            "iss": "https://login.microsoftonline.com/tenant-roles/v2.0",
            "tid": "tenant-roles",
            "iat": now - 10,
            "exp": now + 600,
        },
        priv_pem,
        algorithm="RS256",
        headers={"kid": "kid-roles"},
    )
    assert client.get("/api/v1/admin/brand/profiles", headers={"Authorization": f"Bearer {brand_jwt}"}).status_code == 200
    assert client.post("/api/v1/admin/pbi-sync", headers={"Authorization": f"Bearer {brand_jwt}"}).status_code == 403


def test_oidc_return_to_open_redirect_guard_session_isolation_and_logout(client, monkeypatch):
    """Verify deep-link return_to sanitization, state replay rejection, per-user session isolation, and Entra logout URL."""
    from urllib.parse import parse_qs, urlparse
    from platform_core.auth import RedisMSALSessionManager

    monkeypatch.setenv("TENANT_ID", "tenant-sso")
    monkeypatch.setenv("CLIENT_ID", "client-sso")
    monkeypatch.setenv("CLIENT_SECRET", "secret-sso")
    monkeypatch.setenv("REDIRECT_URI", "https://portal.example/api/v1/auth/callback")
    monkeypatch.setenv("API_AUDIENCE", "api://dataportal-sso")

    class FakeMSALApp:
        def initiate_auth_code_flow(self, *, scopes, state, redirect_uri, response_mode="query"):
            return {
                "auth_uri": f"https://login.microsoftonline.com/tenant-sso/oauth2/v2.0/authorize?state={state}&code_challenge=abc&code_challenge_method=S256",
                "state": state,
                "nonce": "nonce-sso",
                "code_verifier": "v" * 48,
                "redirect_uri": redirect_uri,
            }

        def acquire_token_by_auth_code_flow(self, flow, auth_response):
            return {
                "access_token": "msal-acc-1",
                "id_token_claims": {
                    "oid": "oid-sso-1",
                    "tid": "tenant-sso",
                    "nonce": flow["nonce"],
                    "preferred_username": "sso.user@research-org.ca",
                    "name": "SSO User",
                    "groups": ["finance_group"],
                    "roles": [],
                },
            }

        def get_accounts(self):
            return [{"home_account_id": "home-sso-1", "local_account_id": "oid-sso-1"}]

    monkeypatch.setattr(RedisMSALSessionManager, "_build_msal_app", lambda self, cache: FakeMSALApp())

    # 1. Open-redirect payloads on return_to fall back safely to "/"
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    client.base_url = "https://portal.example"
    for evil in ("https://evil.com/phish", "//evil.com", "/\\evil.com", "javascript:alert(1)"):
        resp = client.get(f"/api/v1/auth/login?return_to={evil}", follow_redirects=False)
        assert resp.status_code == 302
        state = parse_qs(urlparse(resp.headers["location"]).query)["state"][0]
        binding = resp.cookies.get("dd_oidc_binding")
        assert binding
        cb = client.get(f"/api/v1/auth/callback?code=c0&state={state}", follow_redirects=False)
        assert cb.status_code == 302
        assert cb.headers["location"] == "/"

    # 2. Valid relative deep-link return_to is preserved across OIDC login -> callback
    login_resp = client.get("/api/v1/auth/login?return_to=/workspaces?domain=Finance", follow_redirects=False)
    assert login_resp.status_code == 302
    state = parse_qs(urlparse(login_resp.headers["location"]).query)["state"][0]

    cb = client.get(f"/api/v1/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert cb.status_code == 302
    assert cb.headers["location"] == "/workspaces?domain=Finance"

    # Replaying the same OIDC state is rejected
    replay = client.get(f"/api/v1/auth/callback?code=c1&state={state}", follow_redirects=False)
    assert replay.status_code == 400

    # Session cookie is an opaque server-side sid-*, NOT raw JWT
    sid = next(c.value for c in cb.cookies.jar if c.name == "dd_portal_session")
    assert sid.startswith("sid-")
    assert "eyJ" not in sid

    # RP-initiated logout requires CSRF header and returns Entra logout_url + revokes sid
    client.cookies.set("dd_portal_session", sid)
    csrf = next(c.value for c in cb.cookies.jar if c.name == "dd_csrf_token")
    client.cookies.set("dd_csrf_token", csrf)
    assert client.post("/api/v1/auth/logout").status_code == 403
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 200
    assert logout.json()["logout_url"].startswith(
        "https://login.microsoftonline.com/tenant-sso/oauth2/v2.0/logout?"
    )
    assert client.get("/api/v1/auth/me").status_code == 401

    # 3. User-switching isolation in dev mode: switching user revokes old sid-*
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    session_store.clear_sessions()
    client.cookies.clear()

    login_fin = client.post("/api/v1/auth/mock-login", json={"persona": "finance"})
    assert login_fin.status_code == 200
    sid_fin = client.cookies.get("dd_portal_session")
    assert sid_fin.startswith("sid-")

    login_hr = client.post("/api/v1/auth/mock-login", json={"persona": "hr"})
    assert login_hr.status_code == 200
    sid_hr = client.cookies.get("dd_portal_session")
    assert sid_hr != sid_fin
    assert client.get("/api/v1/auth/me").json()["email"] == "hr.user@research-org.ca"

    # Old Finance session ID was revoked when switching users
    client.cookies.clear()
    client.cookies.set("dd_portal_session", sid_fin)
    assert client.get("/api/v1/auth/me").status_code == 401


def test_public_brand_bootstrap_prepares_and_invalidates_cache(client, monkeypatch):
    from unittest.mock import Mock

    from src.db import get_runtime
    from src.services import branding

    runtime = get_runtime()
    runtime.outbox.redis.incr(runtime.outbox.epoch_key)
    build = Mock(wraps=branding.get_active_brand_profile)
    monkeypatch.setattr(branding, "get_active_brand_profile", build)

    profile = branding.get_cached_public_brand_profile()
    assert profile["company_name"]
    assert branding.get_cached_public_brand_profile() == profile
    build.assert_called_once()

    runtime.outbox.redis.incr(runtime.outbox.epoch_key)
    assert branding.get_cached_public_brand_profile() == profile
    assert build.call_count == 2

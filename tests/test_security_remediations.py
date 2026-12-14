"""Security regression tests for dataportal vulnerability remediations."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src import auth as auth_mod
from src.main import app
from src.services import branding, dd_client, session_store, table_api_client
from src.ui import admin as admin_ui


def test_branding_rejects_html_injection_in_company_name_and_alts() -> None:
    with pytest.raises(ValueError):
        branding.preview_brand_profile({"company_name": "Acme</script><script>alert(1)</script>"})
    with pytest.raises(ValueError):
        branding.preview_brand_profile({"logo_alt_en": "Alt\nWithNewline"})
    with pytest.raises(ValueError):
        branding.preview_brand_profile({"logo_alt_fr": "Alt > Bad"})


def test_session_store_binds_csrf_and_prunes_expired_index() -> None:
    session_store.clear_sessions()
    s1 = session_store.create_session(
        oid="u1", email="u1@org.ca", name="U1", department="Finance",
        groups=["g1"], roles=[], ttl_seconds=60, token_exp_epoch=1,  # immediately expired
    )
    s2 = session_store.create_session(
        oid="u2", email="u2@org.ca", name="U2", department="Finance",
        groups=["g1"], roles=[], ttl_seconds=3600,
    )
    client = session_store._redis()
    idx = client.hgetall(session_store._INDEX_KEY)
    assert s1 not in idx
    assert s2 in idx
    rec = session_store.get_session(s2)
    assert rec is not None and isinstance(rec.get("csrf_token"), str) and len(rec["csrf_token"]) >= 32
    session_store.clear_sessions()


def test_session_cookie_csrf_bound_to_server_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.delenv("PLATFORM_AUTH_ENABLED", raising=False)
    session_store.clear_sessions()
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/mock-login", json={"persona": "admin"})
        assert login.status_code == 200
        # Tossed/mismatching cookie + header must fail even if cookie == header!
        client.cookies.set("dd_csrf_token", "tossed-value")
        res = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "tossed-value"})
        assert res.status_code == 403
    session_store.clear_sessions()


def test_table_api_client_never_forwards_session_id_or_unscoped_platform_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    monkeypatch.delenv("PLATFORM_AUTH_TABLE_API_SCOPE", raising=False)
    # Internal session IDs in raw_token are always stripped
    sid_user = auth_mod.AuthenticatedUser(
        oid="u1", email="u1@org.ca", name="U1", department="Finance",
        groups=["g1"], roles=[], raw_token="sid-internal-session-id",
    )
    assert table_api_client.table_api_access_token(sid_user) is None

    # With platform_auth browser_auth() active and no Table API scope, raw_token is NOT forwarded
    from src import platform_auth

    monkeypatch.setattr(platform_auth, "browser_auth", lambda: object())
    browser_user = auth_mod.AuthenticatedUser(
        oid="u1", email="u1@org.ca", name="U1", department="Finance",
        groups=["g1"], roles=[], raw_token="portal-audience-jwt",
    )
    assert table_api_client.table_api_access_token(browser_user) is None


@pytest.mark.anyio
async def test_dd_client_401_403_fails_closed_without_local_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DD_API_URL", "https://dd-api.internal")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DD_API_REQUIRED", "false")

    class _DeniedClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def get(self, url, **_kw):
            return httpx.Response(403, json={"detail": "denied"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(dd_client.httpx, "AsyncClient", lambda **_kw: _DeniedClient())
    assert await dd_client.list_authorized_tables(["Finance"], bearer_token="tok") is None
    assert await dd_client.search_table_page("gl", ["Finance"], bearer_token="tok") is None
    assert await dd_client.get_table_detail("c.s.t", ["Finance"], bearer_token="tok") is None


@pytest.mark.anyio
async def test_validate_entra_token_detects_hasgroups_and_maps_503_on_idp_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from platform_core.auth import IdentityProviderUnavailable

    monkeypatch.setenv("TENANT_ID", "t-1")
    monkeypatch.setenv("CLIENT_ID", "c-1")
    monkeypatch.setenv("API_AUDIENCE", "api://portal")
    monkeypatch.delenv("PLATFORM_AUTH_ENABLED", raising=False)

    fake_validator = AsyncMock()
    fake_validator.validate_token.side_effect = IdentityProviderUnavailable("jwks down")
    monkeypatch.setattr(auth_mod, "_get_jwt_validator", lambda *_a: fake_validator)
    with pytest.raises(HTTPException) as exc:
        await auth_mod._validate_entra_token("hdr.pay.sig")
    assert exc.value.status_code == 503

    fake_validator = AsyncMock()
    fake_validator.validate_token.return_value = type(
        "CoreUser",
        (),
        {
            "oid": "oid-1",
            "email": "u@org.ca",
            "name": "U",
            "groups": (),
            "scopes": ("Portal.Access",),
            "roles": (),
            "app_roles": (),
            "raw_claims": {"tid": "t-1", "oid": "oid-1", "hasgroups": True, "scp": "Portal.Access"},
        },
    )()
    fake_validator.exchange_obo_token.return_value = {"access_token": "graph-tok"}
    fake_validator.resolve_group_overage.return_value = ["finance_group"]
    monkeypatch.setattr(auth_mod, "_get_jwt_validator", lambda *_a: fake_validator)
    user = await auth_mod._validate_entra_token("hdr.pay.sig")
    assert user.groups == ["finance_group"]


def test_admin_insights_csv_export_restricted_to_full_admin() -> None:
    from inspect import getsource

    src = getsource(admin_ui._render_insights_toolbar)
    assert "if user.is_admin:" in src


def test_dataportal_platform_template_and_cd_hardened() -> None:
    root = Path(__file__).resolve().parents[1]
    tpl = (root / "charts" / "data-portal" / "templates" / "platform.yaml").read_text(encoding="utf-8")
    assert 'include "platform-app.networkpolicy" $ui' in tpl
    assert 'include "platform-app.networkpolicy" $app' not in tpl
    cd = (root / ".github" / "workflows" / "cd.yml").read_text(encoding="utf-8")
    assert "security-events: write" not in cd

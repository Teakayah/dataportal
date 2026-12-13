"""Backend unit and integration tests for auth, DuckDB RBAC, services, middleware, and SPA guards."""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import hmac
import io
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import duckdb
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from src import auth, config, db, main
from src.services import analytics, assistant, dd_client, demo_handoff, pbi_sync


# ---------------------------------------------------------------------------
# Authentication, production mock-auth gate, Graph overage, and simulator
# ---------------------------------------------------------------------------


def test_shared_browser_session_uses_delegated_dictionary_scope_and_sign_in_link(client, monkeypatch):
    from src import platform_auth
    from src.routers import portal

    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("PLATFORM_AUTH_ENABLED", "true")
    monkeypatch.setenv("DD_APP_URL", "https://dictionary.example.test")
    scope = "api://dictionary-api/Dictionary.Access"
    monkeypatch.setenv("PLATFORM_AUTH_DICTIONARY_SCOPE", scope)
    record = {
        "session_id": "portal-fixture", "oid": "alice", "email": "alice@example.test",
        "name": "Alice", "roles": [], "groups": ["finance"],
    }

    def acquire(session_id, scopes, *, expected_oid):
        assert (session_id, scopes, expected_oid) == ("portal-fixture", (scope,), "alice")
        return {"access_token": "fixture-dictionary-token"}

    browser = SimpleNamespace(
        session_cookie="fixture-session", groups=AsyncMock(return_value=record["groups"]),
        manager=SimpleNamespace(
            get_session=lambda session: dict(record) if session == "portal-fixture" else None,
            acquire_token_silent=acquire,
        ),
    )
    monkeypatch.setattr(auth, "browser_auth", lambda: browser)
    monkeypatch.setattr(platform_auth, "browser_auth", lambda: browser)
    metadata = AsyncMock(return_value=[])
    monkeypatch.setattr(portal, "list_authorized_tables", metadata)
    assert client.get("/api/v1/portal/bootstrap").status_code == 401
    client.cookies.set("fixture-session", "portal-fixture")
    response = client.get("/api/v1/portal/bootstrap")
    assert response.status_code == 200
    assert response.json()["dd_handoff_url"] == "https://dictionary.example.test/api/v1/auth/login"
    assert metadata.await_args.kwargs["bearer_token"] == "fixture-dictionary-token"


def test_mock_auth_strictly_disabled_in_production(client, monkeypatch):
    """Mock auth endpoints and ``mock-*`` tokens must be rejected when ENVIRONMENT=production."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    assert config.is_mock_auth_enabled() is False

    cfg = client.get("/api/v1/auth/config")
    assert cfg.status_code == 200
    assert cfg.json() == {
        "environment": "production",
        "mock_auth_enabled": False,
        "oidc_enabled": False,
        "authenticated": False,
    }

    personas = client.get("/api/v1/auth/personas")
    assert personas.status_code == 404

    login = client.post("/api/v1/auth/mock-login", json={"persona": "admin"})
    assert login.status_code == 403

    # Before Entra ID is configured, mock-admin Bearer token fails with 500; with Entra configured, fails with 401
    monkeypatch.delenv("TENANT_ID", raising=False)
    monkeypatch.delenv("CLIENT_ID", raising=False)
    assert (
        client.get("/api/v1/portal/bootstrap", headers={"Authorization": "Bearer mock-admin"}).status_code
        == 500
    )

    monkeypatch.setenv("TENANT_ID", "t1")
    monkeypatch.setenv("CLIENT_ID", "c1")
    monkeypatch.setenv("CLIENT_SECRET", "s1")
    auth._VALIDATOR_CACHE.clear()
    assert client.get("/api/v1/auth/config").json()["oidc_enabled"] is True
    monkeypatch.setattr(auth.EntraJWTValidator, "_fetch_jwks", AsyncMock(return_value={}))
    boot = client.get("/api/v1/portal/bootstrap", headers={"Authorization": "Bearer mock-admin"})
    assert boot.status_code == 401


def test_mock_login_cookie_auth_and_logout(client):
    """``mock-login`` sets HttpOnly session + CSRF cookies accepted by ``/me`` and cleared by ``/logout``."""
    unknown = client.post("/api/v1/auth/mock-login", json={"persona": "nonexistent"})
    assert unknown.status_code == 404

    login = client.post("/api/v1/auth/mock-login", json={"persona": "finance"})
    assert login.status_code == 200
    body = login.json()
    assert body["access_token"] == "mock-finance"
    assert body["user"]["department"] == "Finance"
    assert "dd_portal_session" in client.cookies
    assert "dd_csrf_token" in client.cookies

    all_set_cookies = [v for k, v in login.headers.multi_items() if k.lower() == "set-cookie"]
    session_cookies = [v for v in all_set_cookies if "dd_portal_session=" in v]
    csrf_cookies = [v for v in all_set_cookies if "dd_csrf_token=" in v]
    assert len(session_cookies) == 1
    assert len(csrf_cookies) == 1
    cookie_attr = session_cookies[0].lower()
    assert "httponly" in cookie_attr
    assert "samesite=lax" in cookie_attr
    assert "path=/" in cookie_attr
    assert "max-age=3600" in cookie_attr
    assert "httponly" not in csrf_cookies[0].lower()
    assert "samesite=lax" in csrf_cookies[0].lower()

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "finance.user@research-org.ca"

    # Missing or mismatched CSRF header rejects logout with 403
    bad_logout = client.post("/api/v1/auth/logout")
    assert bad_logout.status_code == 403
    assert client.get("/api/v1/auth/me").status_code == 200

    csrf_val = client.cookies.get("dd_csrf_token")
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_val})
    assert logout.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_infer_department_mapping():
    """Verify department inference order and default ``General`` fallback."""
    assert auth._infer_department(["finance_group", "all_employees"]) == "Finance"
    assert auth._infer_department(["research_group"]) == "Research"
    assert auth._infer_department(["hr_group"]) == "HR"
    assert auth._infer_department(["it_group"]) == "IT"
    assert auth._infer_department(["admin_group"]) == "Data Stewardship"
    assert auth._infer_department(["all_employees"]) == "General"
    assert auth._infer_department([]) == "General"


def test_require_admin_ignores_simulation_header(client):
    """Admin routes evaluate real groups even if ``X-Simulate-Groups`` is sent by an admin."""
    headers = {
        "Authorization": "Bearer mock-admin",
        "X-Simulate-Groups": "hr_group",
    }
    # Portal endpoints reflect simulated HR view
    boot = client.get("/api/v1/portal/bootstrap", headers=headers)
    assert boot.status_code == 200
    assert boot.json()["user"]["is_simulating"] is True
    assert boot.json()["user"]["effective_groups"] == ["hr_group"]

    # Admin endpoint still authorizes based on real admin_group
    an = client.get("/api/v1/admin/analytics", headers=headers)
    assert an.status_code == 200


def test_entra_jwt_validation_and_graph_overage(client, monkeypatch):
    """Test RS256 PyJWT validation, OBO Graph overage with pagination, and HTTP 503 without negative caching."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    monkeypatch.setenv("TENANT_ID", "tenant-abc")
    monkeypatch.setenv("CLIENT_ID", "client-xyz")
    monkeypatch.setenv("API_AUDIENCE", "client-xyz")
    monkeypatch.setenv("CLIENT_SECRET", "secret-xyz")
    auth._VALIDATOR_CACHE.clear()

    priv_pem, _, jwk_dict = _generate_rsa_pem_and_jwk("kid-overage")
    now = int(time.time())
    good_token = jwt.encode(
        {
            "oid": "oid-overage-1",
            "tid": "tenant-abc",
            "preferred_username": "alex@research-org.ca",
            "name": "Alex",
            "groups": [],
            "_claim_names": {"groups": "src1"},
            "aud": "client-xyz",
            "iss": "https://login.microsoftonline.com/tenant-abc/v2.0",
            "iat": now - 10,
            "exp": now + 600,
        },
        priv_pem,
        algorithm="RS256",
        headers={"kid": "kid-overage"},
    )

    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token("eyJ.bad.jwt"))

    obo_calls = 0
    graph_calls = 0
    fail_graph = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal obo_calls, graph_calls
        url = str(request.url)
        if url.endswith("/discovery/v2.0/keys"):
            return httpx.Response(200, json={"keys": [jwk_dict]}, request=request)
        if fail_graph:
            raise httpx.ConnectError("graph unreachable", request=request)
        if url.endswith("/oauth2/v2.0/token"):
            obo_calls += 1
            return httpx.Response(200, json={"access_token": "graph-obo-tok"}, request=request)
        graph_calls += 1
        assert request.headers.get("authorization") == "Bearer graph-obo-tok"
        if "skiptoken=page2" not in url:
            return httpx.Response(
                200,
                json={
                    "value": [{"id": "finance_group"}],
                    "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/transitiveMemberOf/microsoft.graph.group?$skiptoken=page2",
                },
                request=request,
            )
        return httpx.Response(200, json={"value": [{"id": "all_employees"}]}, request=request)

    validator = auth.EntraJWTValidator(
        tenant_id="tenant-abc",
        allowed_audiences=["client-xyz"],
        client_id="client-xyz",
        client_secret="secret-xyz",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    auth._VALIDATOR_CACHE[("tenant-abc", ("client-xyz",), "client-xyz", "secret-xyz")] = validator

    user1 = asyncio.run(auth.validate_token(good_token))
    assert user1.oid == "oid-overage-1"
    assert user1.groups == ["finance_group", "all_employees"]
    assert user1.department == "Finance"
    assert obo_calls == 1
    assert graph_calls == 2

    # Second call uses Redis cache without hitting Graph again
    user2 = asyncio.run(auth.validate_token(good_token))
    assert user2.groups == ["finance_group", "all_employees"]
    assert graph_calls == 2

    # Graph failure for a fresh OID raises 503 and is NEVER cached as []
    db.get_runtime().redis.delete("entra:groups:tenant-abc:oid-overage-1")
    fail_graph = True
    with pytest.raises(auth.HTTPException) as exc_info:
        asyncio.run(auth.validate_token(good_token))
    assert exc_info.value.status_code == 503
    assert db.get_runtime().redis.get("entra:groups:tenant-abc:oid-overage-1") is None

    # Recovery works immediately on the next request
    fail_graph = False
    recovered = asyncio.run(auth.validate_token(good_token))
    assert recovered.groups == ["finance_group", "all_employees"]


def _generate_rsa_pem_and_jwk(kid: str = "test-kid-1") -> tuple[bytes, bytes, dict]:
    """Generate an ephemeral 2048-bit RSA keypair and corresponding RS256 JWK."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    jwk_dict = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return priv_pem, pub_pem, jwk_dict


def _b64url(data: bytes) -> str:
    """Encode raw bytes as unpadded base64url for crafted JWT headers/payloads."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def test_real_rs256_jwt_validation_and_rejection(monkeypatch):
    """Exercise real PyJWT RS256 decoding against JWKS (valid, bad sig, exp, iss, aud, alg confusion)."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    monkeypatch.setenv("TENANT_ID", "tenant-real")
    monkeypatch.setenv("CLIENT_ID", "client-real")
    monkeypatch.setenv("API_AUDIENCE", "api://dataportal-real")
    auth._VALIDATOR_CACHE.clear()

    priv_pem, pub_pem, jwk_dict = _generate_rsa_pem_and_jwk("kid-primary")
    other_priv_pem, _, _ = _generate_rsa_pem_and_jwk("kid-other")
    monkeypatch.setattr(
        auth.EntraJWTValidator,
        "_fetch_jwks",
        AsyncMock(return_value={"kid-primary": jwk_dict}),
    )

    now = int(time.time())
    valid_claims = {
        "oid": "oid-real-123",
        "tid": "tenant-real",
        "preferred_username": "maya.patel@research-org.ca",
        "name": "Maya Patel",
        "groups": ["research_group", "all_employees"],
        "aud": "api://dataportal-real",
        "iss": "https://login.microsoftonline.com/tenant-real/v2.0",
        "iat": now - 60,
        "nbf": now - 60,
        "exp": now + 600,
    }

    # 1. Valid RS256-signed token passes real jose verification
    valid_token = jwt.encode(valid_claims, priv_pem, algorithm="RS256", headers={"kid": "kid-primary"})
    user = asyncio.run(auth.validate_token(valid_token))
    assert user.oid == "oid-real-123"
    assert user.email == "maya.patel@research-org.ca"
    assert user.department == "Research"
    assert user.groups == ["research_group", "all_employees"]

    # 2. Wrong RSA private key signature is rejected
    bad_sig_token = jwt.encode(valid_claims, other_priv_pem, algorithm="RS256", headers={"kid": "kid-primary"})
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(bad_sig_token))

    # 3. Expired token is rejected
    expired_claims = {**valid_claims, "exp": now - 120}
    expired_token = jwt.encode(expired_claims, priv_pem, algorithm="RS256", headers={"kid": "kid-primary"})
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(expired_token))

    # 4. Wrong issuer is rejected
    wrong_iss_claims = {**valid_claims, "iss": "https://login.microsoftonline.com/evil-tenant/v2.0"}
    wrong_iss_token = jwt.encode(wrong_iss_claims, priv_pem, algorithm="RS256", headers={"kid": "kid-primary"})
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(wrong_iss_token))

    # 5. Wrong audience is rejected
    wrong_aud_claims = {**valid_claims, "aud": "api://different-app"}
    wrong_aud_token = jwt.encode(wrong_aud_claims, priv_pem, algorithm="RS256", headers={"kid": "kid-primary"})
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(wrong_aud_token))

    # 6. Algorithm confusion (HS256 signed with public PEM) is rejected
    hs256_header = _b64url(json.dumps({"alg": "HS256", "kid": "kid-primary", "typ": "JWT"}).encode("utf-8"))
    hs256_payload = _b64url(json.dumps(valid_claims).encode("utf-8"))
    signing_input = f"{hs256_header}.{hs256_payload}".encode("ascii")
    hs256_sig = _b64url(hmac.new(pub_pem, signing_input, hashlib.sha256).digest())
    hs256_token = f"{hs256_header}.{hs256_payload}.{hs256_sig}"
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(hs256_token))

    # 7. Unsigned alg=none token is rejected
    alg_none_header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    alg_none_payload = _b64url(json.dumps(valid_claims).encode("utf-8"))
    alg_none_token = f"{alg_none_header}.{alg_none_payload}."
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(alg_none_token))


# ---------------------------------------------------------------------------
# DuckDB SQL push-down RBAC, cascade deletes, ACL inheritance, and approvals
# ---------------------------------------------------------------------------


def test_empty_groups_only_matches_select_all_users(client):
    """Empty group list uses ``__no_group_match__`` sentinel and returns only ``SELECT_ALL_USERS`` assets."""
    workspaces = db.list_authorized_workspaces([], include_discoverable=False)
    dashboards = db.list_authorized_dashboards([], include_discoverable=False)

    assert {w["workspace_id"] for w in workspaces} == {"ws-enterprise-kpis"}
    assert {d["dashboard_id"] for d in dashboards} == {
        "db-company-okr",
        "db-data-catalog-adoption",
    }


def test_init_schema_skips_demo_seeding_when_demo_data_false(tmp_path: Path, monkeypatch):
    """Initializing a fresh RO snapshot with ``DEMO_DATA=false`` creates schema without demo rows."""
    db_path = tmp_path / "prod_empty.duckdb"
    monkeypatch.setenv("DEMO_DATA", "false")
    monkeypatch.setenv("PORTAL_SNAPSHOT_PATH", str(db_path))
    monkeypatch.setenv("USER_DATA_PATH", str(db_path))
    db.reset_connections()
    try:
        for tbl in (
            "portal_workspaces",
            "portal_dashboards",
            "portal_permissions",
            "portal_announcements",
            "portal_events",
            "demo_uc_tables",
        ):
            assert db.read_ro_table(tbl) == [], f"Expected empty {tbl} when DEMO_DATA=false"
    finally:
        db.reset_connections()


def test_resolve_access_request_grants_view_or_rejects(client):
    """Approving with ``grant_group`` inserts a ``VIEW`` grant; rejecting does not."""
    req = db.create_access_request(
        user_oid="mock-oid-finance",
        user_email="finance.user@research-org.ca",
        user_name="Finance Analyst",
        asset_type="workspace",
        asset_id="ws-rnd-telemetry",
        justification="Review research project grant metrics.",
    )
    assert db.resolve_access_request("req-does-not-exist", "approved", "admin@research-org.ca", "finance_group") is None

    approved = db.resolve_access_request(req["request_id"], "approved", "admin@research-org.ca", "finance_group")
    assert approved is not None
    assert approved["status"] == "approved"

    perms = db.read_table_merged("portal_permissions")
    assert any(
        p["asset_type"] == "workspace"
        and p["asset_id"] == "ws-rnd-telemetry"
        and p["principal"] == "finance_group"
        and p["privilege"] == "VIEW"
        for p in perms
    )

    # Rejecting a second request leaves permissions untouched
    req2 = db.create_access_request(
        user_oid="mock-oid-finance",
        user_email="finance.user@research-org.ca",
        user_name="Finance Analyst",
        asset_type="workspace",
        asset_id="ws-people-culture",
        justification="Checking HR salaries.",
    )
    rejected = db.resolve_access_request(req2["request_id"], "rejected", "admin@research-org.ca", "finance_group")
    assert rejected is not None
    assert rejected["status"] == "rejected"
    assert not any(
        p["asset_type"] == "workspace"
        and p["asset_id"] == "ws-people-culture"
        and p["principal"] == "finance_group"
        for p in db.read_table_merged("portal_permissions")
    )


def test_upsert_dashboard_parent_acl_inheritance_and_delete_workspace_cascade(client):
    """Dashboards without explicit groups inherit parent workspace ACLs; deleting workspace cascades."""
    ws = db.upsert_workspace(
        {
            "name": "Legal & Compliance",
            "description": "Regulatory reporting workspace.",
            "domain": "Legal",
            "steward_email": "legal@research-org.ca",
            "workspace_url": "https://app.powerbi.com/groups/legal-01",
            "is_discoverable": False,
            "groups": ["it_group", "finance_group"],
        }
    )
    ws_id = ws["workspace_id"]

    # Missing parent workspace raises ValueError
    with pytest.raises(ValueError, match="does not exist"):
        db.upsert_dashboard(
            {
                "workspace_id": "ws-missing",
                "name": "Orphan",
                "description": "Invalid",
                "embed_or_deep_url": "https://app.powerbi.com/groups/x",
                "domain": "Legal",
                "steward_email": "legal@research-org.ca",
            }
        )

    # Empty groups inherits parent workspace ACLs
    dash = db.upsert_dashboard(
        {
            "workspace_id": ws_id,
            "name": "Compliance Audit",
            "description": "Quarterly compliance readiness.",
            "embed_or_deep_url": "https://app.powerbi.com/groups/legal-01/reports/r1",
            "domain": "Legal",
            "steward_email": "legal@research-org.ca",
            "groups": [],
        }
    )
    db_id = dash["dashboard_id"]
    assert set(dash["required_groups"]) == {"it_group", "finance_group"}

    # Cascade delete removes workspace, child dashboard, and all ACLs
    assert db.delete_workspace(ws_id) is True
    assert db.delete_workspace(ws_id) is False

    assert not any(w["workspace_id"] == ws_id for w in db.read_table_merged("portal_workspaces"))
    assert not any(d["dashboard_id"] == db_id for d in db.read_table_merged("portal_dashboards"))
    assert not any(p["asset_id"] in {ws_id, db_id} for p in db.read_table_merged("portal_permissions"))


# ---------------------------------------------------------------------------
# Services: assistant, analytics, dd_client, and pbi_sync
# ---------------------------------------------------------------------------


def test_assistant_intents_rbac_and_optional_llm(client, monkeypatch):
    """Guided assistant respects RBAC, synonym expansion, intent branches, and optional LLM fallback."""
    # Finance asking about "salary" must NOT see restricted HR compensation tables/dashboards
    fin_hr = asyncio.run(
        assistant.answer_where_to_find(
            intent="table_definition",
            question="Where is salary compensation data?",
            effective_groups=["finance_group", "all_employees"],
        )
    )
    assert not any(t["full_name"] == "research_org.hr.compensation_bands" for t in fin_hr["tables"])
    assert not any(d["dashboard_id"] == "db-compensation-equity" and d["has_access"] for d in fin_hr["dashboards"])

    # access_help intent surfaces discoverable restricted HR dashboard with steward guidance
    acc_help = asyncio.run(
        assistant.answer_where_to_find(
            intent="access_help",
            question="workforce headcount positions",
            effective_groups=["finance_group", "all_employees"],
        )
    )
    assert acc_help["recommended_action"] == "Request workspace access"
    assert "hr.steward@research-org.ca" in acc_help["summary"]

    # Optional LLM enrichment succeeds on 200 and falls back cleanly on error
    monkeypatch.setenv("ASSISTANT_LLM_ENDPOINT", "https://llm.internal/v1/summarize")
    monkeypatch.setenv("ASSISTANT_LLM_API_KEY", "secret-key")

    class GoodLLMClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            assert headers == {"Authorization": "Bearer secret-key"}
            assert "candidate_dashboards" in json
            return httpx.Response(200, json={"summary": "LLM curated recommendation."})

    monkeypatch.setattr(assistant.httpx, "AsyncClient", GoodLLMClient)
    llm_ok = asyncio.run(
        assistant.answer_where_to_find(
            intent="kpi_dashboard",
            question="budget variance",
            effective_groups=["finance_group", "all_employees"],
            domain="Finance",
        )
    )
    assert llm_ok["used_llm"] is True
    assert llm_ok["summary"] == "LLM curated recommendation."

    class BrokenLLMClient(GoodLLMClient):
        async def post(self, *args, **kwargs):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(assistant.httpx, "AsyncClient", BrokenLLMClient)
    llm_fallback = asyncio.run(
        assistant.answer_where_to_find(
            intent="kpi_dashboard",
            question="budget variance",
            effective_groups=["finance_group", "all_employees"],
            domain="Finance",
        )
    )
    assert llm_fallback["used_llm"] is False
    assert "Grant Budget & Encumbrance Variance" in llm_fallback["summary"]


def test_assistant_french_strict_domain_lineage_and_access_ranking(client):
    """Guided assistant handles FR accents, strict domain filter, lineage pull, and access ranking."""
    # 1. French accented query resolves Finance grant dashboards & localized FR summary
    fr_grant = asyncio.run(
        assistant.answer_where_to_find(
            intent="kpi_dashboard",
            question="Subventions, périodes budgétaires et engagements",
            effective_groups=["finance_group", "all_employees"],
            locale="fr",
        )
    )
    assert any(d["dashboard_id"] == "db-budget-variance" for d in fr_grant["dashboards"])
    assert "Ouvrez" in fr_grant["summary"]
    assert fr_grant["recommended_action"] == "Ouvrir dans Power BI"

    # 2. Strict domain="IT" filter must exclude Finance dashboards & tables
    it_only = asyncio.run(
        assistant.answer_where_to_find(
            intent="kpi_dashboard",
            question="grant budget variance",
            effective_groups=["finance_group", "it_group", "all_employees"],
            domain="IT",
        )
    )
    assert not any(d["domain"] == "Finance" for d in it_only["dashboards"])
    assert not any((t.get("domain") or "") == "Finance" for t in it_only["tables"])

    # 3. lineage_trace pulls linked Unity Catalog tables from top-matched dashboard
    lineage = asyncio.run(
        assistant.answer_where_to_find(
            intent="lineage_trace",
            question="Grant Budget Variance",
            effective_groups=["finance_group", "all_employees"],
            domain="Finance",
        )
    )
    assert lineage["dashboards"][0].get("linked_tables")
    assert any(
        t["full_name"] == "research_org.finance.grant_awards"
        for t in lineage["tables"]
    )
    assert lineage["recommended_action"] == "Trace source datasets"

    # 4. access_help ranks restricted dashboards ahead of granted dashboards
    acc_rank = asyncio.run(
        assistant.answer_where_to_find(
            intent="access_help",
            question="budget grant research",
            effective_groups=["finance_group", "all_employees"],
        )
    )
    if any(not d["has_access"] for d in acc_rank["dashboards"]) and any(
        d["has_access"] for d in acc_rank["dashboards"]
    ):
        assert not acc_rank["dashboards"][0]["has_access"]


def test_analytics_events_insights_outbox_and_csv(client):
    """Verify event recording, utilization aggregation, outbox enqueueing, and CSV serialization."""
    ev_id = analytics.record_event(
        user_oid="mock-oid-finance",
        user_email="finance.user@research-org.ca",
        department="Finance",
        user_groups=["finance_group"],
        event_type="search",
        query_text="unmapped_metric_xyz",
        results_count=0,
    )
    assert ev_id

    insights = analytics.get_utilization_insights(days=30)
    assert insights["window_days"] == 30
    assert insights["summary"]["dau"] >= 1
    assert insights["summary"]["total_events"] >= 1
    assert any(z["query"] == "unmapped_metric_xyz" for z in insights["zero_result_queries"])

    queued = analytics.enqueue_databricks_utilization_sync("admin@research-org.ca")
    assert queued["status"] == "pending"
    assert queued["pending_queue_depth"] >= 1
    assert queued["target_table"].endswith("portal_utilization_events")

    csv_text = analytics.export_events_csv(days=30)
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[0] == [
        "event_id",
        "user_oid",
        "user_email",
        "department",
        "event_type",
        "asset_type",
        "asset_id",
        "query_text",
        "results_count",
        "timestamp",
    ]
    assert any(r[0] == ev_id for r in rows[1:])


def test_demo_handoff_uses_signed_in_persona_and_rejects_replay(client, monkeypatch):
    secret = "test-key-" + "x" * 32
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET", secret)
    handoff = "/api/v1/auth/demo-handoff?table=research_org.finance.encumbrances&persona=admin"
    assert client.get(handoff, follow_redirects=False).status_code == 401

    login = client.post("/api/v1/auth/mock-login", json={"persona": "finance"})
    assert login.status_code == 200
    assert client.get("/api/v1/portal/bootstrap").json()["dd_handoff_url"] == demo_handoff.HANDOFF_PATH
    response = client.get(handoff, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["cache-control"] == "no-store"
    location = urlsplit(response.headers["location"])
    assert location.netloc == "localhost:8501"
    query = parse_qs(location.query)
    assert set(query) == {"demo_handoff"}
    code = {"code": query["demo_handoff"][0]}
    path = f"{demo_handoff.HANDOFF_PATH}/redeem"
    assert client.post(path, json=code).status_code == 401
    trusted = {"X-Demo-Handoff-Key": secret}
    redeemed = client.post(path, json=code, headers=trusted)
    assert redeemed.status_code == 200
    assert redeemed.json() == {
        "persona": "finance",
        "table": "research_org.finance.encumbrances",
        "session": client.cookies.get("dd_portal_session"),
    }
    assert client.post(path, json=code, headers=trusted).status_code == 401

    monkeypatch.setenv("ENVIRONMENT", "production")
    assert client.get(handoff, follow_redirects=False).status_code == 404
    assert client.post(path, json=code, headers=trusted).status_code == 404


def test_shared_demo_session_verification_and_logout(client, monkeypatch):
    secret = "x" * 48
    assert client.post("/api/v1/auth/mock-login", json={"persona": "finance"}).status_code == 200
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET", secret)
    assert client.get("/api/v1/auth/config").json()["authenticated"]
    session = client.cookies.get("dd_portal_session")
    assert session.startswith("demo-session-")
    request = {"session": session}
    assert client.post("/api/v1/auth/demo-session", json=request).status_code == 401

    internal = {"X-Demo-Handoff-Key": secret}
    response = client.post("/api/v1/auth/demo-session", json=request, headers=internal)
    assert response.json() == {"persona": "finance"}
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/api/v1/auth/me").json()["email"] == "finance.user@research-org.ca"

    assert client.post("/api/v1/auth/demo-session/logout", json=request, headers=internal).status_code == 200
    assert client.post("/api/v1/auth/demo-session", json=request, headers=internal).status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401


def test_demo_handoff_codes_expire(client, monkeypatch):
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET", "x" * 48)
    now = [100.0]
    redis_client = db.get_runtime().redis
    monkeypatch.setattr(redis_client, "_clock", lambda: now[0])
    code = demo_handoff.issue("finance", "")
    now[0] = 160.0
    assert demo_handoff.redeem(code, "x" * 48) is None


def test_joint_demo_keeps_dictionary_failures_out_of_local_catalog(client, monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    personas = tmp_path / "personas.json"
    fin_without_desc = {k: v for k, v in auth.MOCK_PERSONAS["finance"].items() if k not in {"id", "description"}}
    personas.write_text(json.dumps({"finance": fin_without_desc}), encoding="utf-8")
    monkeypatch.setenv("DD_DEMO_PERSONAS_PATH", str(personas))
    monkeypatch.setenv("DD_API_URL", "")

    loaded = auth.get_mock_personas()
    assert loaded["finance"]["description"] == auth.MOCK_PERSONAS["finance"]["description"]

    groups = ["finance_group"]
    assert asyncio.run(dd_client.list_authorized_tables(groups)) is None
    assert asyncio.run(dd_client.search_tables("grant_awards", groups)) == []
    assert asyncio.run(dd_client.get_table_detail("research_org.finance.grant_awards", groups)) is None
    response = client.get("/api/v1/portal/bootstrap", headers={"Authorization": "Bearer mock-finance"})
    assert response.status_code == 200
    assert response.json()["dictionary_catalog_available"] is False
    assert response.json()["tables"] == []
    assert response.json()["workspaces"]


def test_dd_client_fallback_chain_and_simulation_bypass(client, tmp_path, monkeypatch):
    """Verify ``dd-api`` HTTP path, simulation bypass, shared ``dict.duckdb`` RO path, and demo fallback."""
    # 1. Column-level search in local demo UC tables
    col_matches = asyncio.run(
        dd_client.search_tables("committed_amount_cad", ["finance_group"])
    )
    assert any(t["full_name"] == "research_org.finance.encumbrances" for t in col_matches)

    # Malformed table name returns None
    assert asyncio.run(dd_client.get_table_detail("invalid_table", ["admin_group"])) is None

    # 2. Shared companion dict.duckdb read-only fallback
    shared_db = tmp_path / "shared_dict.duckdb"
    sconn = duckdb.connect(str(shared_db))
    sconn.execute(
        """
        CREATE TABLE tables_metadata (
            full_name VARCHAR, catalog_name VARCHAR, schema_name VARCHAR,
            table_name VARCHAR, comment VARCHAR, table_type VARCHAR, updated_at VARCHAR
        )
        """
    )
    sconn.execute("CREATE TABLE permissions_cache (table_full_name VARCHAR, principal VARCHAR)")
    sconn.execute(
        "INSERT INTO tables_metadata VALUES ('main.shared.revenue_daily', 'main', 'shared', 'revenue_daily', 'Shared UC table', 'TABLE', '2026-11-01')"
    )
    sconn.execute("INSERT INTO permissions_cache VALUES ('main.shared.revenue_daily', 'finance_group')")
    sconn.close()

    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(shared_db))
    monkeypatch.setenv("DD_API_URL", "")
    shared_tables = asyncio.run(dd_client.list_authorized_tables(["finance_group"]))
    assert [t["full_name"] for t in shared_tables] == ["main.shared.revenue_daily"]
    assert asyncio.run(dd_client.list_authorized_tables(["hr_group"])) == []

    # 3. DD_API_URL active: used when not simulating, bypassed when is_simulating=True
    monkeypatch.setenv("DD_API_URL", "http://dd-api.internal:8080")
    api_calls = 0

    class FakeDDClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            nonlocal api_calls
            api_calls += 1
            if url.endswith("/api/v1/tables"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "full_name": "main.remote.api_table",
                            "catalog_name": "main",
                            "schema_name": "remote",
                            "table_name": "api_table",
                        }
                    ],
                )
            return httpx.Response(404)

    monkeypatch.setattr(dd_client.httpx, "AsyncClient", FakeDDClient)
    remote = asyncio.run(
        dd_client.list_authorized_tables(["finance_group"], bearer_token="tok", is_simulating=False)
    )
    assert api_calls == 1
    assert remote[0]["full_name"] == "main.remote.api_table"

    # When is_simulating=True, dd-api MUST be bypassed in favor of local push-down query
    sim_tables = asyncio.run(
        dd_client.list_authorized_tables(["finance_group"], bearer_token="tok", is_simulating=True)
    )
    assert api_calls == 1
    assert [t["full_name"] for t in sim_tables] == ["main.shared.revenue_daily"]


def test_dd_client_forwards_enriched_metadata(client, monkeypatch):
    """Verify ``dd_client`` forwards enriched metadata fields from ``dd-api`` responses."""
    monkeypatch.setenv("DD_API_URL", "http://dd-api.internal:8080")
    monkeypatch.setenv("DD_APP_URL", "http://dd-app.internal:8501")

    class EnrichedDDClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            req = httpx.Request("GET", url)
            if url.endswith("/api/v1/tables"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "full_name": "research_org.finance.grant_awards",
                            "catalog_name": "research_org",
                            "schema_name": "finance",
                            "table_name": "grant_awards",
                            "steward_email": "finance.steward@research-org.ca",
                        }
                    ],
                    request=req,
                )
            if url.endswith("/api/v1/search/datasets"):
                assert params == {"q": "encumbrances", "offset": 0, "limit": 50}
                return httpx.Response(
                    200,
                    json={"total_count": 1, "results": [
                        {
                            "full_name": "research_org.finance.encumbrances",
                            "table_description": "Committed but unspent funds.",
                            "steward_email": "finance.steward@research-org.ca",
                            "domain": "Finance",
                            "dq_score": "88",
                            "dq_status": "PASS",
                        }
                    ]},
                    request=req,
                )
            if url.endswith("/api/v1/tables/research_org/finance/grant_awards"):
                return httpx.Response(
                    200,
                    json={
                        "full_name": "research_org.finance.grant_awards",
                        "description": "Awarded grants with funding amounts and sponsor details",
                        "steward_email": "finance.steward@research-org.ca",
                        "domain": "Finance",
                        "dq_score": "70",
                        "dq_status": "WARN",
                        "columns": [
                            {"column_name": "grant_id", "data_type": "VARCHAR", "description": "Grant identifier"}
                        ],
                    },
                    request=req,
                )
            return httpx.Response(404, request=req)

    monkeypatch.setattr(dd_client.httpx, "AsyncClient", EnrichedDDClient)

    listed = asyncio.run(
        dd_client.list_authorized_tables(
            ["finance_group"],
            bearer_token="tok",
            pinned_ids={"research_org.finance.grant_awards"},
        )
    )
    assert listed is not None
    assert listed[0]["domain"] == "Finance"
    assert listed[0]["steward_email"] == "finance.steward@research-org.ca"
    assert listed[0]["is_pinned"] is True

    searched = asyncio.run(
        dd_client.search_tables(
            "encumbrances",
            ["finance_group"],
            bearer_token="tok",
            pinned_ids={"research_org.finance.encumbrances"},
        )
    )
    assert searched[0]["steward_email"] == "finance.steward@research-org.ca"
    assert searched[0]["domain"] == "Finance"
    assert searched[0]["dq_score"] == "88"
    assert searched[0]["dq_status"] == "PASS"
    assert searched[0]["is_pinned"] is True

    detail = asyncio.run(
        dd_client.get_table_detail(
            "research_org.finance.grant_awards",
            ["finance_group"],
            bearer_token="tok",
        )
    )
    assert detail is not None
    assert detail["description"] == "Awarded grants with funding amounts and sponsor details"
    assert detail["steward_email"] == "finance.steward@research-org.ca"
    assert detail["domain"] == "Finance"
    assert detail["dq_score"] == "70"
    assert detail["dq_status"] == "WARN"
    assert len(detail["columns"]) == 1


def test_pbi_sync_live_preserves_curated_fields_and_falls_back(client, monkeypatch):
    """Live Power BI sync updates remote fields while preserving curated metadata & ACLs."""
    monkeypatch.setenv("PBI_TENANT_ID", "pbi-tenant")
    monkeypatch.setenv("PBI_CLIENT_ID", "pbi-client")
    monkeypatch.setenv("PBI_CLIENT_SECRET", "pbi-secret")

    existing_ws_guid = "8c1f2e10-4b2a-491d-9c01-111111111102"
    existing_rpt_guid = "9f01a001-1111-4000-8000-000000000003"
    new_ws_guid = "aaaaaaaa-1111-2222-3333-444444444444"
    new_rpt_guid = "bbbbbbbb-1111-2222-3333-444444444444"

    class FakePbiClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            return httpx.Response(
                200,
                json={"access_token": "pbi-access-token"},
                request=httpx.Request("POST", url),
            )

        async def get(self, url, headers=None):
            req = httpx.Request("GET", url)
            if url.endswith("/groups"):
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {"id": existing_ws_guid, "name": "Finance & Treasury (Renamed by PBI)"},
                            {"id": new_ws_guid, "name": "Newly Imported PBI Workspace"},
                        ]
                    },
                    request=req,
                )
            if url.endswith(f"/groups/{existing_ws_guid}/reports"):
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {
                                "id": existing_rpt_guid,
                                "name": "Operating Margin & Variance (PBI)",
                                "webUrl": "https://app.powerbi.com/groups/fin/reports/updated",
                            }
                        ]
                    },
                    request=req,
                )
            if url.endswith(f"/groups/{new_ws_guid}/reports"):
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {
                                "id": new_rpt_guid,
                                "name": "Imported PBI Report",
                            }
                        ]
                    },
                    request=req,
                )
            return httpx.Response(404, request=req)

    monkeypatch.setattr(pbi_sync.httpx, "AsyncClient", FakePbiClient)
    res = asyncio.run(pbi_sync.run_powerbi_sync("admin@research-org.ca"))
    assert res["sync_mode"] == "live_powerbi_rest_api"
    assert res["workspaces_checked"] == 2
    assert res["dashboards_updated"] == 2

    # Curated fields on ws-finance-treasury & db-budget-variance remain intact
    admin_db = {
        d["dashboard_id"]: d
        for d in db.list_authorized_dashboards(["admin_group"], include_discoverable=True)
    }
    bv = admin_db["db-budget-variance"]
    assert bv["name"] == "Operating Margin & Variance (PBI)"
    assert bv["steward_email"] == "finance.steward@research-org.ca"
    assert bv["domain"] == "Finance"
    assert bv["is_featured"] is True
    assert "research_org.finance.grant_awards" in bv["linked_tables"]
    assert set(bv["required_groups"]) == {"finance_group", "admin_group"}

    # Newly discovered workspace defaults to admin_group only
    new_ws_id = f"ws-{new_ws_guid[:8]}"
    fin_ws = {w["workspace_id"] for w in db.list_authorized_workspaces(["finance_group"], include_discoverable=False)}
    adm_ws = {w["workspace_id"] for w in db.list_authorized_workspaces(["admin_group"], include_discoverable=False)}
    assert new_ws_id not in fin_ws
    assert new_ws_id in adm_ws

    # Failing PBI API falls back to curated reconciliation
    class BrokenPbiClient(FakePbiClient):
        async def post(self, *args, **kwargs):
            raise httpx.ConnectError("Power BI unreachable")

    monkeypatch.setattr(pbi_sync.httpx, "AsyncClient", BrokenPbiClient)
    fallback = asyncio.run(pbi_sync.run_powerbi_sync("admin@research-org.ca"))
    assert fallback["sync_mode"] == "curated_hybrid_reconciliation"


def test_pbi_sync_uses_configured_admin_groups(client, monkeypatch):
    """Newly discovered Power BI workspaces and reports grant ADMIN access to ``ADMIN_GROUPS``."""
    monkeypatch.setenv("ADMIN_GROUPS", "custom-entra-admin-oid, sec-admin-oid")
    monkeypatch.setenv("PBI_TENANT_ID", "pbi-tenant")
    monkeypatch.setenv("PBI_CLIENT_ID", "pbi-client")
    monkeypatch.setenv("PBI_CLIENT_SECRET", "pbi-secret")

    new_ws_guid = "cccccccc-1111-2222-3333-444444444444"
    new_rpt_guid = "dddddddd-1111-2222-3333-444444444444"

    class CustomAdminPbiClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            return httpx.Response(
                200,
                json={"access_token": "pbi-access-token"},
                request=httpx.Request("POST", url),
            )

        async def get(self, url, headers=None):
            req = httpx.Request("GET", url)
            if url.endswith("/groups"):
                return httpx.Response(
                    200,
                    json={"value": [{"id": new_ws_guid, "name": "Custom Admin PBI Workspace"}]},
                    request=req,
                )
            if url.endswith(f"/groups/{new_ws_guid}/reports"):
                return httpx.Response(
                    200,
                    json={"value": [{"id": new_rpt_guid, "name": "Custom Admin PBI Report"}]},
                    request=req,
                )
            return httpx.Response(404, request=req)

    monkeypatch.setattr(pbi_sync.httpx, "AsyncClient", CustomAdminPbiClient)
    res = asyncio.run(pbi_sync.run_powerbi_sync("admin@research-org.ca"))
    assert res["sync_mode"] == "live_powerbi_rest_api"

    new_ws_id = f"ws-{new_ws_guid[:8]}"
    new_db_id = f"db-{new_rpt_guid[:8]}"

    custom_ws = {
        w["workspace_id"]
        for w in db.list_authorized_workspaces(["custom-entra-admin-oid"], include_discoverable=False)
    }
    second_ws = {
        w["workspace_id"]
        for w in db.list_authorized_workspaces(["sec-admin-oid"], include_discoverable=False)
    }
    default_ws = {
        w["workspace_id"]
        for w in db.list_authorized_workspaces(["admin_group"], include_discoverable=False)
    }
    assert new_ws_id in custom_ws
    assert new_ws_id in second_ws
    assert new_ws_id not in default_ws

    custom_db = {
        d["dashboard_id"]
        for d in db.list_authorized_dashboards(["custom-entra-admin-oid"], include_discoverable=False)
    }
    assert new_db_id in custom_db


# ---------------------------------------------------------------------------
# FastAPI security headers, health probes, SPA fallback & traversal guard
# ---------------------------------------------------------------------------


def test_security_headers_and_health_probes(client, monkeypatch):
    """Verify baseline ``platform_core.middleware.SecurityHeadersMiddleware`` headers and generic 503 readiness."""
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert live.headers["x-content-type-options"] == "nosniff"
    assert live.headers["x-frame-options"] == "DENY"
    assert live.headers["cache-control"] == "no-store"
    assert live.headers["x-correlation-id"]
    csp = live.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "strict-transport-security" not in live.headers

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}

    # Dynamic HSTS evaluation when ENVIRONMENT switches to production at runtime
    monkeypatch.setenv("ENVIRONMENT", "production")
    prod_resp = client.get("/health/live")
    assert prod_resp.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

    # Readiness failure logs internally and returns generic detail without leaking internals
    from src.routers import health as health_router

    monkeypatch.setattr(
        health_router,
        "check_readiness",
        lambda: (_ for _ in ()).throw(RuntimeError("/secret/internal/dict.duckdb permission denied")),
    )
    unready = client.get("/health/ready")
    assert unready.status_code == 503
    assert unready.json() == {"detail": "Service not ready"}
    assert "duckdb" not in unready.text.lower()


def test_api_root_and_404_routes(client):
    """Root returns stateless API JSON; unknown ``/api``/``/health`` routes return JSON 404."""
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["ui"] == "streamlit"

    for unknown_route in ("/api", "/api/v1/does-not-exist", "/health", "/health/unknown"):
        res = client.get(unknown_route)
        assert res.status_code == 404

    for bad_path in ("/../src/config.py", "/..%2Fsrc%2Fconfig.py", "/../../.env.example"):
        resp = client.get(bad_path)
        assert "is_mock_auth_enabled" not in resp.text
        assert "ENABLE_MOCK_AUTH" not in resp.text


# ---------------------------------------------------------------------------
# Security hardening regressions (#42 / #30)
# ---------------------------------------------------------------------------


def test_cors_policy_rejects_arbitrary_origins_and_never_pairs_wildcard_with_credentials(client):
    """Verify CORS allows configured dev origins, rejects evil origins, and avoids ``*`` + credentials."""
    from fastapi.middleware.cors import CORSMiddleware

    cors_layer = next(m for m in main.app.user_middleware if m.cls is CORSMiddleware)
    allow_origins = cors_layer.kwargs["allow_origins"]
    allow_credentials = cors_layer.kwargs["allow_credentials"]
    assert "*" not in allow_origins
    assert not (allow_credentials and "*" in allow_origins)
    assert "X-CSRF-Token" in cors_layer.kwargs["allow_headers"]

    evil = client.options(
        "/api/v1/auth/config",
        headers={"Origin": "https://evil.attacker.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in evil.headers

    allowed = client.options(
        "/api/v1/auth/config",
        headers={"Origin": "http://localhost:8000", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:8000"
    assert allowed.headers.get("access-control-allow-credentials") == "true"


def test_cookie_csrf_enforcement_and_bearer_exemption(client, monkeypatch):
    """Cookie-authenticated mutations enforce ``X-CSRF-Token``, while Bearer callers remain exempt."""
    login = client.post("/api/v1/auth/mock-login", json={"persona": "finance"})
    assert login.status_code == 200
    csrf_tok = client.cookies.get("dd_csrf_token")
    assert csrf_tok

    # GET via cookie requires no CSRF header
    assert client.get("/api/v1/auth/me").status_code == 200

    # Cookie-authenticated POST without X-CSRF-Token is blocked with 403
    no_csrf = client.post(
        "/api/v1/portal/preferences",
        json={"asset_type": "dashboard", "asset_id": "db-budget-variance", "pref_type": "pin"},
    )
    assert no_csrf.status_code == 403

    # Mismatched X-CSRF-Token is blocked with 403
    bad_csrf = client.post(
        "/api/v1/portal/preferences",
        headers={"X-CSRF-Token": "wrong-token"},
        json={"asset_type": "dashboard", "asset_id": "db-budget-variance", "pref_type": "pin"},
    )
    assert bad_csrf.status_code == 403

    # Matching X-CSRF-Token succeeds
    ok_csrf = client.post(
        "/api/v1/portal/preferences",
        headers={"X-CSRF-Token": csrf_tok},
        json={"asset_type": "dashboard", "asset_id": "db-budget-variance", "pref_type": "pin"},
    )
    assert ok_csrf.status_code == 200

    # Explicit Authorization: Bearer header remains exempt from CSRF even if cookies are absent
    client.cookies.clear()
    bearer_del = client.delete(
        "/api/v1/portal/preferences?asset_type=dashboard&asset_id=db-budget-variance&pref_type=pin",
        headers={"Authorization": "Bearer mock-finance"},
    )
    assert bearer_del.status_code == 200

    # Production flag sets Secure attribute on session cookies
    monkeypatch.setenv("ENVIRONMENT", "production")
    from fastapi.responses import JSONResponse
    from src.routers.auth_router import _issue_session_cookies

    probe_resp = JSONResponse({"ok": True})
    _issue_session_cookies(probe_resp, "tok-prod", max_age=1800)
    prod_cookies = [v.lower() for v in probe_resp.headers.getlist("set-cookie")]
    assert len(prod_cookies) == 2
    assert all("secure" in c and "samesite=lax" in c and "max-age=1800" in c for c in prod_cookies)


def test_entra_oidc_bff_login_and_callback_flow(client, monkeypatch):
    """Verify OIDC ``/login`` PKCE+binding via ``RedisMSALSessionManager`` and ``/callback`` cookie issuance."""
    from urllib.parse import parse_qs, urlparse
    from platform_core.auth import RedisMSALSessionManager

    # Missing Entra creds -> 503
    assert client.get("/api/v1/auth/login", follow_redirects=False).status_code == 503

    monkeypatch.setenv("TENANT_ID", "tenant-oidc")
    monkeypatch.setenv("CLIENT_ID", "client-oidc")
    monkeypatch.setenv("CLIENT_SECRET", "secret-oidc")
    monkeypatch.setenv("REDIRECT_URI", "https://portal.example/api/v1/auth/callback")
    monkeypatch.setenv("API_AUDIENCE", "api://dataportal-oidc")

    class FakeMSALApp:
        def initiate_auth_code_flow(self, *, scopes, state, redirect_uri, response_mode="query"):
            return {
                "auth_uri": f"https://login.microsoftonline.com/tenant-oidc/oauth2/v2.0/authorize?state={state}&code_challenge=pkce123&code_challenge_method=S256",
                "state": state,
                "nonce": "nonce-oidc",
                "code_verifier": "v" * 48,
                "redirect_uri": redirect_uri,
            }

        def acquire_token_by_auth_code_flow(self, flow, auth_response):
            return {
                "access_token": "msal-access-tok",
                "id_token_claims": {
                    "oid": "oid-oidc-user",
                    "tid": "tenant-oidc",
                    "nonce": flow["nonce"],
                    "preferred_username": "oidc.user@research-org.ca",
                    "name": "OIDC User",
                    "groups": ["finance_group"],
                    "roles": [],
                },
            }

        def get_accounts(self):
            return [{"home_account_id": "home-oidc-1", "local_account_id": "oid-oidc-user"}]

    monkeypatch.setattr(RedisMSALSessionManager, "_build_msal_app", lambda self, cache: FakeMSALApp())

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    client.base_url = "https://portal.example"

    login_resp = client.get("/api/v1/auth/login", follow_redirects=False)
    assert login_resp.status_code == 302
    loc = login_resp.headers["location"]
    parsed_loc = urlparse(loc)
    assert parsed_loc.netloc == "login.microsoftonline.com"
    assert "/tenant-oidc/oauth2/v2.0/authorize" in parsed_loc.path
    qs = parse_qs(parsed_loc.query)
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["code_challenge"][0]
    state = qs["state"][0]

    binding_cookies = [
        v for k, v in login_resp.headers.multi_items() if k.lower() == "set-cookie" and "dd_oidc_binding=" in v
    ]
    assert len(binding_cookies) == 1
    assert "httponly" in binding_cookies[0].lower()

    # Error/missing/tampered state rejection on callback
    assert client.get("/api/v1/auth/callback?error=access_denied").status_code == 401
    assert client.get("/api/v1/auth/callback?code=abc").status_code == 400
    assert client.get("/api/v1/auth/callback?code=abc&state=wrong").status_code == 400

    cb = client.get(f"/api/v1/auth/callback?code=auth-code-123&state={state}", follow_redirects=False)
    assert cb.status_code == 302
    assert cb.headers["location"] == "/"

    issued = [v.lower() for k, v in cb.headers.multi_items() if k.lower() == "set-cookie"]
    assert any("dd_portal_session=" in c and "httponly" in c and "secure" in c for c in issued)
    assert any("dd_csrf_token=" in c and "secure" in c for c in issued)
    sess_val = next(c.value for c in cb.cookies.jar if c.name == "dd_portal_session")
    client.cookies.set("dd_portal_session", sess_val)
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["oid"] == "oid-oidc-user"


def test_jwks_kid_rotation_refresh_and_empty_subject_rejection(monkeypatch):
    """Unseen ``kid`` triggers forced JWKS refresh; empty ``oid``/``sub`` claims are rejected."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "false")
    monkeypatch.setenv("TENANT_ID", "tenant-rot")
    monkeypatch.setenv("CLIENT_ID", "api://rot")
    monkeypatch.setenv("API_AUDIENCE", "api://rot")
    auth._VALIDATOR_CACHE.clear()

    old_priv, _, old_jwk = _generate_rsa_pem_and_jwk("kid-old")
    new_priv, _, new_jwk = _generate_rsa_pem_and_jwk("kid-new")

    fetch_count = 0

    async def fake_fetch_jwks(self) -> dict:
        nonlocal fetch_count
        fetch_count += 1
        return {"kid-new": new_jwk} if fetch_count > 1 else {"kid-old": old_jwk}

    monkeypatch.setattr(auth.EntraJWTValidator, "_fetch_jwks", fake_fetch_jwks)

    now = int(time.time())
    old_token = jwt.encode(
        {
            "oid": "oid-old-1",
            "tid": "tenant-rot",
            "preferred_username": "old@research-org.ca",
            "groups": ["research_group"],
            "aud": "api://rot",
            "iss": "https://login.microsoftonline.com/tenant-rot/v2.0",
            "iat": now - 10,
            "exp": now + 600,
        },
        old_priv,
        algorithm="RS256",
        headers={"kid": "kid-old"},
    )
    assert asyncio.run(auth.validate_token(old_token)).oid == "oid-old-1"

    rotated_token = jwt.encode(
        {
            "oid": "oid-rot-1",
            "tid": "tenant-rot",
            "preferred_username": "rot@research-org.ca",
            "groups": ["research_group"],
            "aud": "api://rot",
            "iss": "https://login.microsoftonline.com/tenant-rot/v2.0",
            "iat": now - 10,
            "exp": now + 600,
        },
        new_priv,
        algorithm="RS256",
        headers={"kid": "kid-new"},
    )
    user = asyncio.run(auth.validate_token(rotated_token))
    assert user.oid == "oid-rot-1"
    assert fetch_count == 2

    # Empty oid and sub must be rejected even with a valid signature
    no_sub_token = jwt.encode(
        {
            "oid": "",
            "sub": "",
            "tid": "tenant-rot",
            "preferred_username": "ghost@research-org.ca",
            "groups": ["research_group"],
            "aud": "api://rot",
            "iss": "https://login.microsoftonline.com/tenant-rot/v2.0",
            "iat": now - 10,
            "exp": now + 600,
        },
        new_priv,
        algorithm="RS256",
        headers={"kid": "kid-new"},
    )
    with pytest.raises(ValueError, match="Invalid or expired"):
        asyncio.run(auth.validate_token(no_sub_token))


def test_csv_formula_injection_sanitization(client):
    """Spreadsheet formula prefixes (raw or whitespace-padded) are escaped with ``'`` in CSV exports."""
    payloads = [
        "=cmd|'/C calc'!A0",
        "+SUM(1,2)",
        "-1+1",
        "@SUM(1,1)",
        "\t=2+2",
        "  =HYPERLINK(\"http://evil\")",
    ]
    for q in payloads:
        analytics.record_event(
            user_oid="mock-oid-finance",
            user_email="finance.user@research-org.ca",
            department="Finance",
            user_groups=["finance_group"],
            event_type="search",
            query_text=q,
            results_count=0,
        )

    csv_resp = client.get(
        "/api/v1/admin/analytics/export.csv",
        headers={"Authorization": "Bearer mock-admin"},
    )
    assert csv_resp.status_code == 200
    rows = list(csv.reader(io.StringIO(csv_resp.text)))
    exported_queries = {row[7] for row in rows[1:]}
    for q in payloads:
        assert f"'{q}" in exported_queries
        assert q not in exported_queries


def test_url_scheme_validation_in_catalog_and_pbi_sync(client, monkeypatch):
    """Reject non-HTTP(S) URLs on admin catalog writes and fall back safely in PBI sync."""
    admin_headers = {"Authorization": "Bearer mock-admin"}
    for bad_url in ("javascript:alert(1)", "data:text/html,<script>alert(1)</script>", "vbscript:msgbox", "ftp://files/x"):
        ws_bad = client.post(
            "/api/v1/admin/workspaces",
            headers=admin_headers,
            json={
                "name": "Unsafe Workspace",
                "description": "Reject bad URL scheme",
                "domain": "Enterprise",
                "steward_email": "admin@research-org.ca",
                "workspace_url": bad_url,
                "groups": ["admin_group"],
            },
        )
        assert ws_bad.status_code == 422

        db_bad = client.post(
            "/api/v1/admin/dashboards",
            headers=admin_headers,
            json={
                "workspace_id": "ws-enterprise-kpis",
                "name": "Unsafe Dashboard",
                "description": "Reject bad URL scheme",
                "embed_or_deep_url": bad_url,
                "domain": "Enterprise",
                "steward_email": "admin@research-org.ca",
                "groups": ["admin_group"],
            },
        )
        assert db_bad.status_code == 422

    # PBI sync replaces unsafe webUrl with trusted https://app.powerbi.com/... fallback
    assert pbi_sync._safe_pbi_url("javascript:alert(1)", "https://app.powerbi.com/safe") == "https://app.powerbi.com/safe"
    assert pbi_sync._safe_pbi_url("https://app.powerbi.com/groups/g1/reports/r1", "https://app.powerbi.com/safe") == "https://app.powerbi.com/groups/g1/reports/r1"


def test_dd_client_identifier_validation_and_escaping(client, monkeypatch):
    """Reject unsafe Unity Catalog table segments with 400 and URL-encode valid segments."""
    fin_headers = {"Authorization": "Bearer mock-finance"}
    for bad_segment in ("budget%3Fevil=1", "budget;drop"):
        resp = client.get(f"/api/v1/portal/tables/main/finance/{bad_segment}", headers=fin_headers)
        assert resp.status_code == 400
    assert dd_client.is_valid_table_segment("budget..variance") is False
    assert dd_client.is_valid_table_segment("budget_variance") is True

    monkeypatch.setenv("DD_API_URL", "http://dd-api.internal:8080")
    monkeypatch.setenv("DD_APP_URL", "https://dd.internal")
    requested_urls: list[str] = []

    class EscapingDDClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            requested_urls.append(url)
            return httpx.Response(
                200,
                json={"full_name": "main.fin-ops.kpi-1", "columns": []},
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(dd_client.httpx, "AsyncClient", EscapingDDClient)
    detail = asyncio.run(
        dd_client.get_table_detail("main.fin-ops.kpi-1", ["finance_group"], bearer_token="tok", is_simulating=False)
    )
    assert detail is not None
    assert requested_urls == ["http://dd-api.internal:8080/api/v1/tables/main/fin-ops/kpi-1"]
    assert detail["dd_app_link"] == "https://dd.internal/?table=main.fin-ops.kpi-1"


def test_preferences_events_assistant_guards_and_dynamic_announcements(client, monkeypatch):
    """Verify asset_id existence/RBAC checks, LLM response guards, and dynamic announcement groups."""
    fin_headers = {"Authorization": "Bearer mock-finance"}
    admin_headers = {"Authorization": "Bearer mock-admin"}

    # Hidden non-discoverable workspace & nonexistent table rejected with 404 on /preferences and /events
    for asset_type, asset_id in [("workspace", "ws-platform-finops"), ("table", "research_org.hr.compensation_bands")]:
        pref = client.post(
            "/api/v1/portal/preferences",
            headers=fin_headers,
            json={"asset_type": asset_type, "asset_id": asset_id, "pref_type": "pin"},
        )
        assert pref.status_code == 404

        ev = client.post(
            "/api/v1/portal/events",
            headers=fin_headers,
            json={"event_type": "workspace_open", "asset_type": asset_type, "asset_id": asset_id},
        )
        assert ev.status_code == 404

    # Dictionary handoff app event remains valid
    dd_ev = client.post(
        "/api/v1/portal/events",
        headers=fin_headers,
        json={"event_type": "dictionary_handoff", "asset_type": "app", "asset_id": "datadictionary"},
    )
    assert dd_ev.status_code == 200

    # Assistant domain max_length=100 enforced
    long_domain = client.post(
        "/api/v1/portal/assistant",
        headers=fin_headers,
        json={"intent": "kpi_dashboard", "domain": "x" * 101, "question": "Where is budget variance?"},
    )
    assert long_domain.status_code == 422

    # Assistant LLM non-dict / non-string responses fall back safely; long strings capped at 2000 chars
    monkeypatch.setenv("ASSISTANT_LLM_ENDPOINT", "https://llm.internal/summarize")
    responses_iter = iter([["not-a-dict"], {"summary": 12345}, {"summary": "A" * 2500}])

    class GuardedLLMClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return httpx.Response(200, json=next(responses_iter), request=httpx.Request("POST", "https://llm.internal/summarize"))

    monkeypatch.setattr(assistant.httpx, "AsyncClient", GuardedLLMClient)
    for expected_used in (False, False):
        res = asyncio.run(
            assistant.answer_where_to_find(
                intent="kpi_dashboard",
                question="budget variance",
                effective_groups=["finance_group"],
                domain="Finance",
            )
        )
        assert res["used_llm"] is expected_used

    capped = asyncio.run(
        assistant.answer_where_to_find(
            intent="kpi_dashboard",
            question="budget variance",
            effective_groups=["finance_group"],
            domain="Finance",
        )
    )
    assert capped["used_llm"] is True
    assert len(capped["summary"]) == 2000

    # Dynamic groups in GET /api/v1/admin/announcements (custom group beyond original 8)
    ws_custom = client.post(
        "/api/v1/admin/workspaces",
        headers=admin_headers,
        json={
            "name": "Legal Compliance Hub",
            "description": "Legal regulatory reporting.",
            "domain": "Legal",
            "steward_email": "legal@research-org.ca",
            "workspace_url": "https://app.powerbi.com/groups/legal-01",
            "groups": ["legal_compliance_group"],
        },
    )
    assert ws_custom.status_code == 201
    ann = client.post(
        "/api/v1/admin/announcements",
        headers=admin_headers,
        json={
            "title": "Legal Retention Notice",
            "body": "Updated retention policy for Q4.",
            "category": "notice",
            "target_groups": ["legal_compliance_group"],
        },
    )
    assert ann.status_code == 201
    ann_id = ann.json()["announcement_id"]
    listed = client.get("/api/v1/admin/announcements", headers=admin_headers)
    assert listed.status_code == 200
    assert any(a["announcement_id"] == ann_id for a in listed.json())


def test_joint_browser_login_uses_a_cookie_and_resumes_dictionary_link(client, monkeypatch):
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET", "fixture-" * 8)
    table = "research_org.finance.encumbrances"
    form = {"persona": "finance", "open_dictionary": "1", "table": table}
    denied = client.post("/api/v1/auth/demo-browser-login", data=form, headers={"Origin": "https://other.invalid"})
    assert denied.status_code == 403

    logged_in = client.post(
        "/api/v1/auth/demo-browser-login",
        data=form,
        headers={"Origin": "http://localhost:8000"},
        follow_redirects=False,
    )
    assert logged_in.status_code == 303
    assert logged_in.headers["location"] == f"/api/v1/auth/demo-handoff?table={table}"
    assert "HttpOnly" in logged_in.headers["set-cookie"]
    assert client.get("/api/v1/auth/me").json()["email"] == "finance.user@research-org.ca"
    handoff = client.get(logged_in.headers["location"], follow_redirects=False)
    assert handoff.status_code == 303
    assert "demo_handoff=" in handoff.headers["location"]

    monkeypatch.setenv("ENVIRONMENT", "production")
    assert client.post("/api/v1/auth/demo-browser-login", data=form, follow_redirects=False).status_code == 404


def test_demo_session_theme_roundtrip_and_browser_login_cookie(client, monkeypatch):
    secret = "theme-key-" + "x" * 38
    monkeypatch.setenv("DD_DEMO_HANDOFF_SECRET", secret)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    trusted = {"X-Demo-Handoff-Key": secret}

    # Sign in and persist a dark preference on the active demo session from Dictionary
    login = client.post("/api/v1/auth/mock-login", json={"persona": "finance"})
    assert login.status_code == 200
    session_id = client.cookies.get("dd_portal_session")
    assert session_id and session_id.startswith("demo-session-")

    sync_resp = client.post(
        "/api/v1/auth/demo-session/theme",
        json={"session": session_id, "theme_mode": "dark"},
        headers=trusted,
    )
    assert sync_resp.status_code == 200
    assert sync_resp.json() == {"theme_mode": "dark"}

    # validate_demo_session & demo-handoff/redeem return the saved theme_mode
    session_resp = client.post("/api/v1/auth/demo-session", json={"session": session_id}, headers=trusted)
    assert session_resp.status_code == 200
    assert session_resp.json() == {"persona": "finance", "theme_mode": "dark"}

    handoff = client.get("/api/v1/auth/demo-handoff?table=research_org.finance.encumbrances", follow_redirects=False)
    assert handoff.status_code == 303
    handoff_query = parse_qs(urlsplit(handoff.headers["location"]).query)
    assert handoff_query.get("theme") == ["dark"]
    redeemed = client.post(
        "/api/v1/auth/demo-handoff/redeem",
        json={"code": handoff_query["demo_handoff"][0]},
        headers=trusted,
    )
    assert redeemed.status_code == 200
    assert redeemed.json()["theme_mode"] == "dark"

    # Fresh browser login from Dictionary sign-in flow propagates saved dark preference in cookie and handoff URL
    client.cookies.clear()
    table = "research_org.finance.encumbrances"
    logged_in = client.post(
        "/api/v1/auth/demo-browser-login",
        data={"persona": "finance", "open_dictionary": "1", "table": table},
        headers={"Origin": "http://localhost:8000"},
        follow_redirects=False,
    )
    assert logged_in.status_code == 303
    assert f"theme=dark" in logged_in.headers["location"]
    assert client.cookies.get("platform_theme_mode") == "dark"

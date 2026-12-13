"""Phase 5 tests for Data Portal Discovery-to-API self-service UX."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from src.services.table_api_client import (
    build_consumer_snippets,
    clear_published_apis_cache,
    fetch_authorized_published_apis,
    request_api_publication,
)

_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clear_api_cache():
    clear_published_apis_cache()
    yield
    clear_published_apis_cache()


def test_portal_table_api_client_and_locale_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TABLE_DATA_API_URL", raising=False)
    assert fetch_authorized_published_apis() == {}

    def _fake_get(url: str, **_kwargs: Any) -> httpx.Response:
        assert url == "http://table-api.local/api/v1/tables"
        return httpx.Response(
            200,
            json=[
                {
                    "dataset_id": "prod_catalog.research.clinical_trials",
                    "catalog_name": "prod_catalog",
                    "schema_name": "research",
                    "table_name": "clinical_trials",
                    "allowed_columns": ["trial_id", "study_name"],
                    "allow_sorting": True,
                }
            ],
        )

    monkeypatch.setattr(httpx, "get", _fake_get)
    apis = fetch_authorized_published_apis(base_url="http://table-api.local", bearer_token="tok")
    assert "prod_catalog.research.clinical_trials" in apis

    snippets = build_consumer_snippets(apis["prod_catalog.research.clinical_trials"], api_base_url="http://table-api.local")
    assert "/prod_catalog/research/clinical_trials/query" in snippets["curl"]
    assert "/api/v1/tables/prod_catalog/research/clinical_trials/schema" == snippets["schema_url"].removeprefix("http://table-api.local")

    def _fake_post(url: str, json: dict[str, Any], **_kwargs: Any) -> httpx.Response:
        return httpx.Response(201, json={"dataset_id": "prod_catalog.research.new_ds", "approval_status": "pending"})

    monkeypatch.setattr(httpx, "post", _fake_post)
    ok, ds = request_api_publication("prod_catalog", "research", "new_ds", "Need programmatic export")
    # Unconfigured env still reports error when base_url omitted
    assert ok is False
    ok2, ds2 = request_api_publication(
        "prod_catalog",
        "research",
        "new_ds",
        "Need programmatic export",
        base_url="http://table-api.local",
        bearer_token="tok",
    )
    assert ok2 is True and ds2 == "prod_catalog.research.new_ds"

    en = json.loads((_ROOT / "locale" / "en.json").read_text(encoding="utf-8"))
    fr = json.loads((_ROOT / "locale" / "fr.json").read_text(encoding="utf-8"))
    assert set(en["api_ux"].keys()) == set(fr["api_ux"].keys())


def test_portal_render_table_card_with_api_badge_and_drawer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TABLE_DATA_API_URL", "http://table-api.local")
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *_a, **_kw: httpx.Response(
            200,
            json=[
                {
                    "dataset_id": "prod_catalog.finance.gl_transactions",
                    "catalog_name": "prod_catalog",
                    "schema_name": "finance",
                    "table_name": "gl_transactions",
                    "allowed_columns": ["transaction_id", "amount"],
                    "freshness_at": "2026-12-12T06:00:00Z",
                }
            ],
        ),
    )

    def _run_card() -> None:
        from src.auth import AuthenticatedUser
        from src.ui.cards import render_table_card
        from src.ui.dialogs import _render_table_api_drawer

        user = AuthenticatedUser(
            oid="u1",
            name="Tester",
            email="tester@contoso.com",
            department="Finance",
            groups=("finance_analysts",),
        )
        render_table_card(
            user,
            {"full_name": "prod_catalog.finance.gl_transactions", "domain": "Finance", "table_description": "GL"},
            locale="en",
            api_summary={"dataset_id": "prod_catalog.finance.gl_transactions"},
        )
        _render_table_api_drawer(
            {"full_name": "prod_catalog.finance.gl_transactions", "columns": [{"column_name": "transaction_id"}]},
            locale="en",
        )

    at = AppTest.from_function(_run_card).run()
    assert not at.exception
    assert len(at.expander) == 1
    assert "API Available" in at.expander[0].label


def test_assistant_results_wires_published_api_badge_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.auth import AuthenticatedUser
    from src.ui import assistant_results as ar

    seen: list[tuple[str | None, dict[str, Any] | None]] = []
    monkeypatch.setattr(
        ar,
        "fetch_authorized_published_apis",
        lambda *, bearer_token=None, **_kw: {
            "prod_catalog.finance.gl_transactions": {"dataset_id": "prod_catalog.finance.gl_transactions"}
        }
        if bearer_token == "portal-raw-jwt"
        else {},
    )
    monkeypatch.setattr(
        ar,
        "render_table_card",
        lambda user, tb, *, api_summary=None, **_kw: seen.append((user.raw_token, api_summary)),
    )
    monkeypatch.setattr(ar, "render_eyebrow", lambda *_a, **_kw: None)

    user = AuthenticatedUser(
        oid="u1",
        name="Finance",
        email="finance@contoso.com",
        department="Finance",
        groups=("finance_group",),
        raw_token="portal-raw-jwt",
    )
    ar.render_definition_results(
        user,
        {
            "tables": [{"full_name": "prod_catalog.finance.gl_transactions"}],
            "dashboards": [],
            "stewards": [],
        },
        locale="en",
    )
    assert seen == [("portal-raw-jwt", {"dataset_id": "prod_catalog.finance.gl_transactions"})]

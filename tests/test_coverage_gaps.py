"""Coverage gap tests for Data Portal admin_audit, assistant_results, and dialogs API drawer."""
from __future__ import annotations

from typing import Any

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from src.auth import AuthenticatedUser
from src.services import admin_audit


def test_admin_audit_correlation_and_filters(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    clean = admin_audit.normalize_correlation_id("cid-\r\n123\x00")
    assert clean == "cid-123"
    generated = admin_audit.normalize_correlation_id("x" * 200)
    assert len(generated) == 36

    h1 = admin_audit.hash_request_payload({"a": 1, "b": 2})
    h2 = admin_audit.hash_request_payload({"b": 2, "a": 1})
    assert h1 == h2


def test_assistant_results_all_goal_branches_and_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.ui import assistant_results as ar

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        ar,
        "fetch_authorized_published_apis",
        lambda **_kw: {"c.s.t1": {"dataset_id": "c.s.t1"}},
    )
    monkeypatch.setattr(
        ar,
        "render_table_card",
        lambda _u, tb, *, api_summary=None, **kw: calls.append({"tb": tb["full_name"], "api": api_summary, "prefix": kw.get("key_prefix")}),
    )
    monkeypatch.setattr(ar, "render_dashboard_card", lambda *_a, **_kw: None)
    monkeypatch.setattr(ar, "render_steward_cards", lambda *_a, **_kw: None)
    monkeypatch.setattr(ar, "render_eyebrow", lambda *_a, **_kw: None)

    class _DummyExp:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(ar.st, "expander", lambda *_a, **_kw: _DummyExp())

    user = AuthenticatedUser(
        oid="u1",
        name="Fin",
        email="fin@contoso.com",
        department="Finance",
        groups=("finance_group",),
        raw_token="tok-1",
    )
    res = {
        "tables": [{"full_name": "c.s.t1"}, {"full_name": "c.s.t2"}],
        "dashboards": [{"dashboard_id": "d1", "name": "D1", "domain": "Finance", "description": "desc", "has_access": False, "linked_tables": []}],
        "stewards": [{"domain": "Finance", "steward_email": "s@c.com", "asset_names": ["D1"]}],
        "domain": "Finance",
        "question": "grants",
    }

    ar.render_kpi_results(user, res, locale="en")
    ar.render_lineage_results(user, res, locale="en")
    ar.render_access_results(user, res, locale="en")

    assert {"tb": "c.s.t1", "api": {"dataset_id": "c.s.t1"}, "prefix": "asst_kpi_sec"} in calls
    assert {"tb": "c.s.t1", "api": {"dataset_id": "c.s.t1"}, "prefix": "asst_lin_extra"} in calls
    assert {"tb": "c.s.t1", "api": {"dataset_id": "c.s.t1"}, "prefix": "asst_acc_tbl"} in calls


def test_dialogs_table_api_drawer_deprecated_and_submit_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TABLE_DATA_API_URL", "http://table-api.local")
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, **_kw: httpx.Response(
            200,
            json=[
                {
                    "dataset_id": "c.s.dep",
                    "catalog_name": "c",
                    "schema_name": "s",
                    "table_name": "dep",
                    "deprecation_status": "deprecated",
                }
            ],
            request=httpx.Request("GET", url),
        ),
    )

    def _fake_post(url: str, json: dict[str, Any], **_kw: Any) -> httpx.Response:
        if json["justification"].startswith("fail"):
            return httpx.Response(500, text="boom", request=httpx.Request("POST", url))
        return httpx.Response(201, json={"dataset_id": "c.s.new"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", _fake_post)

    def _run_drawer() -> None:
        from src.ui.dialogs import _render_table_api_drawer

        _render_table_api_drawer({"full_name": "c.s.dep", "columns": []}, locale="en", bearer_token="tok")
        _render_table_api_drawer({"full_name": "c.s.new", "columns": [{"column_name": "id"}]}, locale="en", bearer_token="tok")

    at = AppTest.from_function(_run_drawer).run()
    assert not at.exception and len(at.expander) == 2

    just = next(ti for ti in at.text_input if ti.key == "portal_api_just_c.s.new")
    just.set_value("ab")
    next(b for b in at.button if b.key == "portal_api_sub_c.s.new").click()
    at = at.run()
    assert at.warning

    just = next(ti for ti in at.text_input if ti.key == "portal_api_just_c.s.new")
    just.set_value("Need API access")
    next(b for b in at.button if b.key == "portal_api_sub_c.s.new").click()
    at = at.run()
    assert at.success

    just = next(ti for ti in at.text_input if ti.key == "portal_api_just_c.s.new")
    just.set_value("fail this request")
    next(b for b in at.button if b.key == "portal_api_sub_c.s.new").click()
    at = at.run()
    assert at.error

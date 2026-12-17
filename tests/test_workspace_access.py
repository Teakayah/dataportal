from unittest.mock import AsyncMock

import httpx
import pytest

from src.services import dd_client


@pytest.mark.anyio
async def test_bounded_link_checks(monkeypatch):
    monkeypatch.setenv("DD_API_URL", "https://dictionary")
    names = {f"a.b.{i:03}" for i in range(101)}
    request = AsyncMock(side_effect=[httpx.Response(200, json=["a.b.000"]), httpx.Response(200, json=["a.b.100"])])
    monkeypatch.setattr(dd_client, "_dictionary_request", request)
    for token, simulation, requested in [(None, False, names), ("token", True, names), ("token", False, set())]:
        assert not await dd_client.authorized_link_names([], requested, token, simulation)
    request.assert_not_awaited()
    assert await dd_client.authorized_link_names([], names, "token", False) == {"a.b.000", "a.b.100"}
    assert [len(call.kwargs["names"]) for call in request.await_args_list] == [100, 1]
    assert all(call.args == ("https://dictionary/api/v1/tables/authorized-names", "token")
               for call in request.await_args_list)


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [httpx.Response(403), httpx.Response(503), httpx.Response(200, text="invalid"),
                                     httpx.Response(200, json=["unrequested"]), httpx.ReadTimeout("timeout")])
async def test_failed_batch_discards_prior_grants(monkeypatch, failure):
    monkeypatch.setenv("DD_API_URL", "https://dictionary")
    monkeypatch.setattr(dd_client, "_dictionary_request",
                        AsyncMock(side_effect=[httpx.Response(200, json=["000"]), failure]))
    assert not await dd_client.authorized_link_names([], {f"{i:03}" for i in range(101)}, "token", False)

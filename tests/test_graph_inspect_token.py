"""debug_token inspection (OQ1-A) and the token-free response models."""

import logging

import httpx
import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.errors import ErrorKind, GraphError, GraphUsageError
from feedhelm_mcp.graph.models import GranularScope, IgAccount, PublishingLimit, TokenInfo
from feedhelm_mcp.redact.redactor import Redactor
from tests.fakes.graph_fixtures import (
    debug_token_payload,
    error_body,
    ig_account_payload,
    publishing_limit_payload,
)

APP_ID = "1234567890"
ACCOUNT = "1784000000"


# --- models ---


def test_token_info_full():
    payload = debug_token_payload(expires_at=1800000000, data_access_expires_at=1790000000)["data"]
    payload["unexpected"] = "ignored"  # type: ignore[index]
    info = TokenInfo.model_validate(payload)
    assert info.is_valid is True
    assert info.type == "SYSTEM_USER"
    assert info.app_id == APP_ID
    assert info.application == "Example App"
    assert info.expires_at == 1800000000
    assert info.data_access_expires_at == 1790000000
    assert info.issued_at == 1700000000
    assert info.scopes == ["instagram_basic"]
    assert info.granular_scopes == [GranularScope(scope="instagram_basic", target_ids=["1784000000"])]
    assert info.user_id == "9876543210"
    assert info.error is None


def test_token_info_minimal_defaults():
    info = TokenInfo.model_validate({"is_valid": False})
    assert info.scopes == [] and info.granular_scopes == []
    assert info.expires_at is None and info.error is None and info.app_id is None


def test_token_info_error():
    info = TokenInfo.model_validate(
        debug_token_payload(is_valid=False, error={"code": 190, "message": "m", "subcode": 463})["data"]
    )
    assert info.error is not None and info.error.code == 190 and info.error.subcode == 463


def test_ig_account():
    acct = IgAccount.model_validate(ig_account_payload())
    assert (acct.id, acct.username, acct.media_count) == (ACCOUNT, "example_account", 3)


def test_publishing_limit():
    lim = PublishingLimit.from_response(publishing_limit_payload(2))
    assert (lim.quota_usage, lim.quota_total, lim.quota_duration) == (2, 50, 86400)


def test_publishing_limit_empty():
    lim = PublishingLimit.from_response({"data": []})
    assert lim.quota_usage is None and lim.quota_total is None and lim.quota_duration is None


def test_no_model_field_can_hold_a_credential():
    forbidden = {"access_token", "input_token", "secret", "value", "app_secret"}
    for model in (TokenInfo, IgAccount, PublishingLimit, GranularScope):
        assert forbidden.isdisjoint(model.model_fields), model


# --- inspect_token ---


def _route(fake_graph: respx.MockRouter, **kw):
    return fake_graph.get("/v27.0/debug_token")


async def test_inspect_token_sends_bearer_pair_and_input_token(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str, meta_like_canary: str
):
    route = _route(fake_graph).respond(200, json=debug_token_payload())
    info = await graph_client.inspect_token(APP_ID, SecretStr(canary))
    assert isinstance(info, TokenInfo) and info.is_valid
    request = route.calls.last.request
    assert request.headers["authorization"] == f"Bearer {APP_ID}|{canary}"
    assert request.url.params["input_token"] == meta_like_canary
    assert canary not in str(request.url)


async def test_pair_is_registered_with_redactor(
    graph_client: GraphClient, fake_graph: respx.MockRouter, graph_redactor: Redactor, canary: str
):
    _route(fake_graph).respond(200, json=debug_token_payload())
    await graph_client.inspect_token(APP_ID, SecretStr(canary))
    assert canary not in graph_redactor.scrub(f"{APP_ID}|{canary}")


async def test_invalid_token_answered_200_returns_info(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str
):
    err = {"code": 190, "message": "expired", "subcode": 463}
    _route(fake_graph).respond(200, json=debug_token_payload(is_valid=False, error=err))
    info = await graph_client.inspect_token(APP_ID, SecretStr(canary))
    assert info.is_valid is False and info.error is not None and info.error.code == 190


async def test_http_error_leaks_nothing(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str, meta_like_canary: str
):
    body = error_body(1, message=f"bad {meta_like_canary} and {canary}")
    _route(fake_graph).respond(400, json=body)
    with pytest.raises(GraphError) as exc_info:
        await graph_client.inspect_token(APP_ID, SecretStr(canary))
    err = exc_info.value
    for text in (str(err), repr(err), err.meta_message, repr(err.args)):
        assert canary not in text and meta_like_canary not in text
    for value in vars(err).values():
        assert not isinstance(value, httpx.Request | httpx.URL)


async def test_log_line_is_path_only(
    graph_client: GraphClient,
    fake_graph: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    canary: str,
    meta_like_canary: str,
):
    _route(fake_graph).respond(200, json=debug_token_payload())
    with caplog.at_level(logging.DEBUG):
        await graph_client.inspect_token(APP_ID, SecretStr(canary))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "/v27.0/debug_token" in text
    for forbidden in ("input_token", canary, meta_like_canary):
        assert forbidden not in text


async def test_uses_app_account_key(graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str):
    limit = error_body(4, message="limit")
    route = _route(fake_graph).respond(429, json=limit)
    with pytest.raises(GraphError) as first:
        await graph_client.inspect_token(APP_ID, SecretStr(canary))
    assert first.value.kind is ErrorKind.RATE_LIMITED
    assert route.call_count == 1
    with pytest.raises(GraphError) as second:
        await graph_client.inspect_token(APP_ID, SecretStr(canary))
    assert second.value.local is True and route.call_count == 1
    # a block on "app" does not affect another account key
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, json=ig_account_payload())
    result = await graph_client.get(ACCOUNT, account_key=ACCOUNT)
    assert result.status == 200


async def test_other_account_block_does_not_block_inspection(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str
):
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(429, json=error_body(4, message="limit"))
    with pytest.raises(GraphError):
        await graph_client.get(ACCOUNT, account_key=ACCOUNT)
    _route(fake_graph).respond(200, json=debug_token_payload())
    assert (await graph_client.inspect_token(APP_ID, SecretStr(canary))).is_valid


async def test_retries_transient(graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str):
    route = _route(fake_graph)
    route.side_effect = [
        httpx.Response(500, json=error_body(2)),
        httpx.Response(200, json=debug_token_payload()),
    ]
    info = await graph_client.inspect_token(APP_ID, SecretStr(canary))
    assert info.is_valid and route.call_count == 2


@pytest.mark.parametrize("bad", ["12ab", "", "1 2"])
async def test_bad_app_id_refused_before_call(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str, bad: str
):
    route = _route(fake_graph).respond(200, json=debug_token_payload())
    with pytest.raises(GraphUsageError):
        await graph_client.inspect_token(bad, SecretStr(canary))
    assert route.call_count == 0


async def test_missing_token(graph_client_no_token: GraphClient, fake_graph: respx.MockRouter, canary: str):
    route = _route(fake_graph).respond(200, json=debug_token_payload())
    with pytest.raises(GraphError) as exc_info:
        await graph_client_no_token.inspect_token(APP_ID, SecretStr(canary))
    assert exc_info.value.kind is ErrorKind.TOKEN_MISSING and exc_info.value.local is True
    assert route.call_count == 0


async def test_public_get_still_refuses_input_token(graph_client: GraphClient):
    with pytest.raises(GraphUsageError):
        await graph_client.get("debug_token", params={"input_token": "x"})

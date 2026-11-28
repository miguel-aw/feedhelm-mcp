"""GraphClient: Bearer header, path and host guards, response mapping, logging."""

import logging

import httpx
import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import (
    FORBIDDEN_PARAMS,
    GraphClient,
    GraphResponse,
)
from feedhelm_mcp.graph.errors import (
    ErrorKind,
    GraphError,
    GraphTransportError,
    GraphUsageError,
    TokenInvalidError,
)
from feedhelm_mcp.graph.http import build_async_client
from feedhelm_mcp.graph.pacing import RequestPacer
from feedhelm_mcp.graph.retry import RetryPolicy
from feedhelm_mcp.redact.redactor import Redactor
from tests.fakes.clock import FakeClock
from tests.fakes.graph_fixtures import error_body, usage_headers

ACCOUNT = "1234567890"
OK = {"username": "example_account", "media_count": 3}


async def test_get_sends_bearer_and_no_token_in_url(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    route = fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, json=OK)
    result = await graph_client.get(ACCOUNT, params={"fields": "username,media_count"})
    assert isinstance(result, GraphResponse)
    assert result.status == 200
    assert result.data == OK
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer " + meta_like_canary
    assert request.url.host == "graph.facebook.com"
    assert request.url.params["fields"] == "username,media_count"
    assert meta_like_canary not in str(request.url)
    assert all(meta_like_canary not in v for v in request.url.params.values())
    assert meta_like_canary not in request.content.decode()


async def test_post_sends_form_without_token(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    route = fake_graph.post(f"/v27.0/{ACCOUNT}/media").respond(200, json={"id": "1"})
    await graph_client.post(ACCOUNT, "media", data={"caption": "x"})
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer " + meta_like_canary
    assert request.content.decode() == "caption=x"
    assert meta_like_canary not in str(request.url)


async def test_configured_version_and_host_are_used(graph_redactor: Redactor, fake_clock: FakeClock) -> None:
    settings = Settings(graph_version="v26.0", graph_host="graph.example.test")
    with respx.mock(base_url="https://graph.example.test") as router:
        route = router.get(f"/v26.0/{ACCOUNT}").respond(200, json=OK)
        async with build_async_client(settings) as http:
            client = GraphClient(
                http,
                settings,
                SecretStr("tok"),
                graph_redactor,
                RequestPacer(0, clock=fake_clock.now, sleep=fake_clock.sleep),
                RetryPolicy(),
                sleep=fake_clock.sleep,
            )
            await client.get(ACCOUNT)
        assert route.call_count == 1


BAD_SEGMENTS = [
    "https://evil.example/x",
    "//evil.example",
    "123/../../x",
    "a/b",
    "..",
    "",
    "a?b=1",
    "a#b",
    "debug token",
]


BAD_SEGMENTS += ["a.b", "a%2Fb", "a%2fb"]


async def test_conversation_id_with_dash_is_allowed(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(url__regex=r".*/aWdfZAG06-Q1x_9$").respond(200, json={"id": "x"})
    await graph_client.get("aWdfZAG06-Q1x_9")
    assert route.call_count == 1


@pytest.mark.parametrize("segment", BAD_SEGMENTS)
async def test_unsafe_segment_refused_before_http(
    segment: str, graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    with pytest.raises(GraphUsageError):
        await graph_client.get(segment)
    with pytest.raises(GraphUsageError):
        await graph_client.post(ACCOUNT, segment)
    assert fake_graph.calls.call_count == 0


async def test_no_segments_refused(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    with pytest.raises(GraphUsageError):
        await graph_client.get()
    assert fake_graph.calls.call_count == 0


@pytest.mark.parametrize(
    "key", ["access_token", "ACCESS_TOKEN", "appsecret_proof", "client_secret", "app_secret", "input_token"]
)
async def test_credential_named_params_refused(
    key: str, graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    assert key.lower() in FORBIDDEN_PARAMS
    with pytest.raises(GraphUsageError):
        await graph_client.get(ACCOUNT, params={key: "v"})
    with pytest.raises(GraphUsageError):
        await graph_client.post(ACCOUNT, data={key: "v"})
    assert fake_graph.calls.call_count == 0


async def test_token_value_in_params_refused(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    with pytest.raises(GraphUsageError) as info:
        await graph_client.get(ACCOUNT, params={"fields": "x" + meta_like_canary})
    assert meta_like_canary not in str(info.value)
    with pytest.raises(GraphUsageError):
        await graph_client.post(ACCOUNT, data={"caption": meta_like_canary})
    assert fake_graph.calls.call_count == 0


async def test_host_guard_refuses_foreign_host(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    http = graph_client._http
    for base in (
        "https://evil.example/v27.0/",
        "http://graph.facebook.com/v27.0/",
        "https://graph.facebook.com:8443/v27.0/",
    ):
        http.base_url = httpx.URL(base)
        with pytest.raises(GraphUsageError):
            await graph_client.get(ACCOUNT)
    assert fake_graph.calls.call_count == 0


async def test_response_metadata(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    headers = {"facebook-api-version": "v27.0", **usage_headers(app={"call_count": 3})}
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, json=OK, headers=headers)
    result = await graph_client.get(ACCOUNT)
    assert result.api_version == "v27.0"
    assert result.usage is not None
    assert graph_client.last_usage == result.usage
    assert graph_client.last_api_version == "v27.0"


async def test_list_body_is_wrapped(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, json=[1, 2])
    assert (await graph_client.get(ACCOUNT)).data == {"data": [1, 2]}


@pytest.mark.parametrize("content", [b"not json", b"7", b'"s"'])
async def test_non_object_success_is_unknown(
    content: bytes, graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, content=content)
    with pytest.raises(GraphError) as info:
        await graph_client.get(ACCOUNT)
    assert info.value.kind is ErrorKind.UNKNOWN


async def test_error_response_is_typed_and_redacted(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    body = error_body(190, 463, message=f"bad {meta_like_canary} here")
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(400, json=body)
    with pytest.raises(TokenInvalidError) as info:
        await graph_client.get(ACCOUNT)
    err = info.value
    assert err.http_status == 400
    assert err.trace_id == "AbC123"
    assert meta_like_canary not in str(err) + repr(err) + err.meta_message


async def test_missing_token_makes_no_call(
    graph_client_no_token: GraphClient, fake_graph: respx.MockRouter
) -> None:
    with pytest.raises(GraphError) as info:
        await graph_client_no_token.get(ACCOUNT)
    assert info.value.kind is ErrorKind.TOKEN_MISSING
    assert info.value.local is True
    assert info.value.hint_key == "fix.token_missing"
    assert fake_graph.calls.call_count == 0


@pytest.mark.parametrize(("method", "unknown"), [("get", False), ("post", True)])
async def test_transport_error_has_no_chain(
    method: str, unknown: bool, graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.route(method=method.upper(), path=f"/v27.0/{ACCOUNT}").mock(
        side_effect=httpx.ConnectTimeout("boom")
    )
    with pytest.raises(GraphTransportError) as info:
        await getattr(graph_client, method)(ACCOUNT)
    err = info.value
    assert err.type_name == "ConnectTimeout"
    assert err.outcome_unknown is unknown
    assert err.__cause__ is None
    assert err.__context__ is None


async def test_one_clean_log_record_per_attempt(
    graph_client: GraphClient,
    fake_graph: respx.MockRouter,
    meta_like_canary: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, json=OK)
    with caplog.at_level(logging.DEBUG):
        await graph_client.get(ACCOUNT, params={"fields": "username"})
    records = [r for r in caplog.records if r.getMessage().startswith("graph")]
    assert len(records) == 1
    text = records[0].getMessage()
    assert "GET" in text
    assert f"/v27.0/{ACCOUNT}" in text
    for forbidden in (meta_like_canary, "authorization", "Bearer", "?"):
        assert forbidden.lower() not in text.lower()


async def test_requests_are_paced(
    graph_client: GraphClient, fake_graph: respx.MockRouter, fake_clock: FakeClock
) -> None:
    fake_graph.get(f"/v27.0/{ACCOUNT}").respond(200, json=OK)
    await graph_client.get(ACCOUNT)
    await graph_client.get(ACCOUNT)
    assert fake_clock.sleeps == [1.0]


async def test_delete_sends_one_bearer_request_without_token_in_url(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    route = fake_graph.delete("/v27.0/123").respond(200, json={"success": True})
    result = await graph_client.delete("123")
    assert result.data == {"success": True}
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer " + meta_like_canary
    assert request.url.host == "graph.facebook.com"
    assert meta_like_canary not in str(request.url)
    assert route.call_count == 1


async def test_delete_is_never_retried_on_5xx(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.delete("/v27.0/123").respond(503, json={})
    with pytest.raises(GraphError):
        await graph_client.delete("123")
    assert route.call_count == 1


async def test_delete_transport_error_is_unknown_and_not_retried(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.delete("/v27.0/123").mock(side_effect=httpx.ReadTimeout("boom"))
    with pytest.raises(GraphTransportError) as info:
        await graph_client.delete("123")
    assert info.value.outcome_unknown is True
    assert route.call_count == 1


async def test_delete_error_body_is_classified(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    fake_graph.delete("/v27.0/123").respond(400, json=error_body(100, subcode=2207073))
    with pytest.raises(GraphError) as info:
        await graph_client.delete("123")
    assert info.value.kind is ErrorKind.UNSUPPORTED_MEDIA_TYPE

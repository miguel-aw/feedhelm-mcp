"""Client retry behaviour: GET backoff, POST once, cooldown and lock-out, session factory."""

import httpx
import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphClient, graph_session
from feedhelm_mcp.graph.errors import (
    AccountLockedError,
    GraphError,
    GraphTransportError,
    RateLimitedError,
    TransientGraphError,
)
from feedhelm_mcp.redact.redactor import Redactor
from tests.fakes.clock import FakeClock
from tests.fakes.graph_fixtures import error_body, usage_headers

ACCOUNT = "1234567890"
PATH = f"/v27.0/{ACCOUNT}"
OK = {"username": "example_account", "media_count": 3}


async def test_get_retries_transient_then_succeeds(
    graph_client: GraphClient, fake_graph: respx.MockRouter, fake_clock: FakeClock
) -> None:
    route = fake_graph.get(PATH).mock(
        side_effect=[
            httpx.Response(500, json=error_body(2)),
            httpx.ConnectTimeout("boom"),
            httpx.Response(200, json=OK),
        ]
    )
    result = await graph_client.get(ACCOUNT)
    assert result.data == OK
    assert route.call_count == 3
    assert len(fake_clock.sleeps) >= 2
    assert all(0 <= s <= 8.0 for s in fake_clock.sleeps)


async def test_get_gives_up_after_max_attempts(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(PATH).respond(500, json=error_body(2))
    with pytest.raises(TransientGraphError):
        await graph_client.get(ACCOUNT)
    assert route.call_count == 3


@pytest.mark.parametrize(
    ("code", "subcode"),
    [(190, 463), (200, 5258005), (4, None), (17, None), (613, None), (10, None), (100, None)],
)
async def test_get_not_retried_for_non_transient(
    code: int, subcode: int | None, graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(PATH).respond(400, json=error_body(code, subcode))
    with pytest.raises(GraphError):
        await graph_client.get(ACCOUNT)
    assert route.call_count == 1


async def test_post_500_is_sent_once(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.post(PATH).respond(500, json=error_body(2))
    with pytest.raises(GraphError):
        await graph_client.post(ACCOUNT, data={"a": "b"})
    assert route.call_count == 1


async def test_post_timeout_is_sent_once_with_unknown_outcome(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.post(PATH).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(GraphTransportError) as info:
        await graph_client.post(ACCOUNT)
    assert info.value.outcome_unknown is True
    assert route.call_count == 1


async def test_rate_limit_cools_down_that_key_only(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(PATH).respond(400, json=error_body(4))
    with pytest.raises(RateLimitedError):
        await graph_client.get(ACCOUNT, account_key="acct")
    assert route.call_count == 1
    with pytest.raises(RateLimitedError) as info:
        await graph_client.get(ACCOUNT, account_key="acct")
    assert info.value.local is True
    assert route.call_count == 1
    fake_graph.get(PATH).respond(200, json=OK)
    assert (await graph_client.get(ACCOUNT, account_key="other")).data == OK


async def test_buc_regain_time_sets_cooldown(
    graph_client: GraphClient, fake_graph: respx.MockRouter, fake_clock: FakeClock
) -> None:
    buc = {"1": [{"type": "instagram", "call_count": 100, "estimated_time_to_regain_access": 5}]}
    route = fake_graph.get(PATH).respond(400, json=error_body(4), headers=usage_headers(buc=buc))
    with pytest.raises(RateLimitedError):
        await graph_client.get(ACCOUNT, account_key="acct")
    fake_clock.advance(299)
    with pytest.raises(RateLimitedError):
        await graph_client.get(ACCOUNT, account_key="acct")
    assert route.call_count == 1
    fake_clock.advance(2)
    fake_graph.get(PATH).respond(200, json=OK)
    assert (await graph_client.get(ACCOUNT, account_key="acct")).data == OK


async def test_account_lock_stops_all_calls(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get(PATH).respond(400, json=error_body(200, 5258005))
    with pytest.raises(AccountLockedError):
        await graph_client.get(ACCOUNT)
    post_route = fake_graph.post(PATH).respond(200, json={"id": "1"})
    for key in ("default", "other"):
        with pytest.raises(AccountLockedError) as info:
            await graph_client.get(ACCOUNT, account_key=key)
        assert info.value.local is True
        with pytest.raises(AccountLockedError):
            await graph_client.post(ACCOUNT, account_key=key)
    assert route.call_count == 1
    assert post_route.call_count == 0


async def test_retry_attempts_are_paced(
    graph_client: GraphClient, fake_graph: respx.MockRouter, fake_clock: FakeClock
) -> None:
    fake_graph.get(PATH).mock(
        side_effect=[httpx.Response(500, json=error_body(2)), httpx.Response(200, json=OK)]
    )
    await graph_client.get(ACCOUNT)
    # Total virtual time between the two attempts is at least the pacer interval.
    assert sum(fake_clock.sleeps) >= 1.0


async def test_graph_session_wires_pacer_and_closes(
    fake_graph: respx.MockRouter, fake_clock: FakeClock, meta_like_canary: str
) -> None:
    settings = Settings(min_request_interval_seconds=2.5)
    redactor = Redactor()
    route = fake_graph.get(PATH).respond(200, json=OK)
    async with graph_session(
        settings,
        SecretStr(meta_like_canary),
        redactor,
        clock=fake_clock.now,
        sleep=fake_clock.sleep,
    ) as client:
        await client.get(ACCOUNT)
        await client.get(ACCOUNT)
        http = client._http
        assert not http.is_closed
    assert route.call_count == 2
    assert 2.5 in fake_clock.sleeps
    assert http.is_closed

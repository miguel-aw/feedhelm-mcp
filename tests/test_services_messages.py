"""DM read service: GET-only, untrusted marking, server-side window and own-identity, no ids out."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import respx

from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.services.messages import (
    CONVERSATION_LIST_FALLBACK_FIELDS,
    CONVERSATION_LIST_FIELDS,
    MESSAGE_DETAIL_MAX,
    MESSAGE_TEXT_MAX_CHARS,
    THREAD_FIELDS,
    OwnIdentity,
    list_conversations,
    messaging_node,
    read_own_identity,
    read_thread,
)
from feedhelm_mcp.services.rawfields import time_field, timestamp_field
from tests.fakes.engage_graph import conversations_list, dm_message, thread
from tests.fakes.graph_fixtures import error_body

IG = "1784000000"
OTHER = "9990000042"
NOW = datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)
CONV = "aWdfZGFtbXk"
OWN = OwnIdentity(ids=frozenset({IG}), username="shop_example")
MARGIN = 300


def _in(minutes: int, sender: str, text: str = "hello") -> dict[str, object]:
    when = NOW - timedelta(minutes=minutes)
    if sender == "them":
        return dm_message(when, OTHER, "fan_one", text, IG, "shop_example", message_id=f"mid.{minutes}")
    return dm_message(when, IG, "shop_example", text, OTHER, "fan_one", message_id=f"mid.{minutes}")


def test_rawfields_time_and_key() -> None:
    assert timestamp_field({"timestamp": "2026-11-20T10:00:00+0000"}) is not None
    assert timestamp_field({"created_time": "2026-11-20T10:00:00+0000"}, "created_time") is not None
    assert timestamp_field({"created_time": "2026-11-20T10:00:00+0000"}) is None
    assert time_field({"t": 1_700_000_000}, "t") == datetime.fromtimestamp(1_700_000_000, tz=UTC)
    assert time_field({"t": 1_700_000_000.5}, "t") is not None
    assert time_field({"t": "2026-11-20T10:00:00+0000"}, "t") is not None
    for bad in (True, "2026-11-20T10:00:00", "garbage", None, [], 10**30):
        assert time_field({"t": bad}, "t") is None


def test_messaging_node() -> None:
    assert messaging_node("graph.instagram.com", IG) == "me"
    assert messaging_node("graph.facebook.com", IG) == IG


async def test_list_sends_nested_fields(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    row = {
        "id": CONV,
        "updated_time": "2026-11-20T11:00:00+0000",
        "messages": {"data": [_in(60, "them")]},
    }
    route = conversations_list(fake_graph, IG, [row])
    page = await list_conversations(graph_client, IG, IG, OWN, limit=10, after=None)
    params = route.calls[0].request.url.params
    assert params["platform"] == "instagram"
    assert params["limit"] == "10"
    assert params["fields"] == CONVERSATION_LIST_FIELDS
    assert CONVERSATION_LIST_FIELDS == "id,updated_time,messages.limit(1){from,to,created_time}"
    assert len(route.calls) == 1
    assert page.items[0].conversation_id == CONV
    other = page.items[0].other_username
    assert other is not None and other.origin == "username" and other.text == "fan_one"
    assert page.untrusted_notice == UNTRUSTED_NOTICE


async def test_list_falls_back_once_on_code_100(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    row = {"id": CONV, "updated_time": 1_763_640_000}
    route = conversations_list(fake_graph, IG, [row], nested=False)
    page = await list_conversations(graph_client, IG, IG, OWN, limit=5, after="PAGE2")
    assert len(route.calls) == 2
    assert route.calls[1].request.url.params["fields"] == CONVERSATION_LIST_FALLBACK_FIELDS
    assert CONVERSATION_LIST_FALLBACK_FIELDS == "id,updated_time"
    assert route.calls[1].request.url.params["after"] == "PAGE2"
    assert page.items[0].other_username is None
    assert page.items[0].updated_time is not None


async def test_other_error_propagates_without_fallback(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.get(f"/v27.0/{IG}/conversations").respond(400, json=error_body(200, 2534041))
    with pytest.raises(GraphError) as info:
        await list_conversations(graph_client, IG, IG, OWN, limit=5, after=None)
    assert info.value.hint_key == "fix.dm_access_disabled"
    assert len(route.calls) == 1


@pytest.mark.parametrize("limit", [0, 21, -1])
async def test_bad_limit_no_http(graph_client: GraphClient, fake_graph: respx.MockRouter, limit: int) -> None:
    with pytest.raises(ValueError):
        await list_conversations(graph_client, IG, IG, OWN, limit=limit, after=None)
    assert len(fake_graph.calls) == 0


async def test_bad_cursor_no_http(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    with pytest.raises(ValueError):
        await list_conversations(graph_client, IG, IG, OWN, limit=5, after="http://x/y")
    assert len(fake_graph.calls) == 0


async def test_list_next_cursor_opaque(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    conversations_list(
        fake_graph, IG, [{"id": CONV, "updated_time": "2026-11-20T11:00:00+0000"}], next_cursor="P2"
    )
    page = await list_conversations(graph_client, IG, IG, OWN, limit=5, after=None)
    assert page.next_cursor == "P2"
    assert "example.invalid" not in page.model_dump_json()


async def test_thread_request_and_shape(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = thread(fake_graph, CONV, [_in(10, "them", "hi there"), _in(30, "me", "welcome")])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert len(route.calls) == 1
    assert route.calls[0].request.url.params["fields"] == THREAD_FIELDS
    assert THREAD_FIELDS == "messages.limit(20){id,created_time,from,to,message}"
    assert MESSAGE_DETAIL_MAX == 20
    messages = facts.thread.messages
    assert [m.from_me for m in messages] == [False, True]
    assert messages[0].text is not None and messages[0].text.origin == "message"
    assert facts.thread.reply_window == "open"
    assert facts.thread.window_closes_at == NOW - timedelta(minutes=10) + timedelta(hours=24)
    assert facts.recipient_id == OTHER
    other = facts.thread.other_username
    assert other is not None and other.text == "fan_one"


async def test_thread_output_has_no_ids(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    thread(fake_graph, CONV, [_in(10, "them"), _in(30, "me")])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    dumped = facts.thread.model_dump_json()
    for forbidden in (OTHER, IG, "mid.10", "mid.30", "attachments", "http"):
        assert forbidden not in dumped
    assert "recipient" not in dumped
    assert set(json.loads(dumped)["messages"][0]) == {"created_time", "from_me", "text"}


async def test_thread_caps_at_twenty_and_2000_chars(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    many = [_in(i + 1, "them", "x" * 3000) for i in range(25)]
    thread(fake_graph, CONV, many)
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert len(facts.thread.messages) == MESSAGE_DETAIL_MAX
    text = facts.thread.messages[0].text
    assert text is not None and len(text.text) == MESSAGE_TEXT_MAX_CHARS == 2000


async def test_from_me_by_username_only(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    mine = dm_message(NOW - timedelta(minutes=5), "8880000001", "Shop_Example", "yes", OTHER, "fan_one")
    theirs = dm_message(NOW - timedelta(minutes=20), OTHER, "fan_one", "q?", "8880000001", "shop_example")
    thread(fake_graph, CONV, [mine, theirs])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert [m.from_me for m in facts.thread.messages] == [True, False]
    assert facts.recipient_id == OTHER


async def test_unknown_sender_closes_the_gate(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    ghost = {"id": "m1", "created_time": "2026-11-20T11:50:00+0000", "message": "hmm"}
    thread(fake_graph, CONV, [ghost, _in(120, "them")])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert facts.thread.messages[0].from_me is None
    assert facts.thread.reply_window == "unknown"
    assert facts.recipient_id is None


async def test_window_closed_after_24h(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    thread(fake_graph, CONV, [_in(60 * 30, "them")])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert facts.thread.reply_window == "closed"


async def test_ambiguous_recipient_is_none(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    other_two = dm_message(NOW - timedelta(minutes=9), "9990000099", "fan_two", "me too", IG, "shop_example")
    thread(fake_graph, CONV, [other_two, _in(10, "them")])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert facts.recipient_id is None


async def test_message_text_untrusted_and_stripped(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    thread(fake_graph, CONV, [_in(10, "them", "abc" + chr(0x202E) + "evil" + chr(7))])
    facts = await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    dumped = facts.thread.model_dump_json()
    assert chr(0x202E) not in dumped and chr(7) not in dumped
    assert facts.thread.untrusted_notice == UNTRUSTED_NOTICE


async def test_read_own_identity(graph_client: GraphClient, fake_graph: respx.MockRouter) -> None:
    route = fake_graph.get(f"/v27.0/{IG}").respond(200, json={"id": IG, "username": "Shop_Example"})
    own = await read_own_identity(graph_client, IG)
    assert own == OwnIdentity(ids=frozenset({IG}), username="shop_example")
    assert len(route.calls) == 1
    fake_graph.get(f"/v27.0/{IG}").respond(200, json={"id": IG})
    assert (await read_own_identity(graph_client, IG)).username is None


async def test_every_request_is_get(graph_client: GraphClient, get_only_graph: respx.MockRouter) -> None:
    conversations_list(get_only_graph, IG, [{"id": CONV, "updated_time": "2026-11-20T11:00:00+0000"}])
    thread(get_only_graph, CONV, [_in(10, "them")])
    await list_conversations(graph_client, IG, IG, OWN, limit=5, after=None)
    await read_thread(graph_client, CONV, IG, OWN, NOW, MARGIN)
    assert {call.request.method for call in get_only_graph.calls} == {"GET"}
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


def test_service_has_no_write_calls() -> None:
    from pathlib import Path

    import feedhelm_mcp.services.messages as module

    source = Path(module.__file__).read_text()
    assert ".post(" not in source and ".delete(" not in source

"""list_conversations and read_conversation over the MCP harness, gated by the messages capability."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import respx

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, READ_ONLY
from tests.fakes.engage_graph import conversations_list, dm_message, thread
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.graph_fixtures import error_body, hostile_texts
from tests.fakes.publish_graph import IG
from tests.mcp_harness import result_json

OTHER = "9990000042"
CONV = "aWdfZGFtbXk"
NAMES = ("list_conversations", "read_conversation")


def _now() -> datetime:
    return datetime.now(UTC)


def _account(router: respx.MockRouter) -> respx.Route:
    return router.get(f"/v27.0/{IG}").respond(200, json={"id": IG, "username": "shop_example"})


def _them(minutes: int, text: str = "hello") -> dict[str, Any]:
    return dm_message(_now() - timedelta(minutes=minutes), OTHER, "fan_one", text, IG, "shop_example",
                      message_id="mid.secret.1")  # fmt: skip


def _mine(minutes: int, text: str = "thanks") -> dict[str, Any]:
    return dm_message(_now() - timedelta(minutes=minutes), IG, "shop_example", text, OTHER, "fan_one",
                      message_id="mid.secret.2")  # fmt: skip


async def test_listed_only_with_messages_capability(canary: str) -> None:
    for caps in ([], ["comments"], ["publish", "comments", "delete"]):
        names = {x.name for x in await EngageToolRig(canary, write_capabilities=caps).tools()}
        assert not set(NAMES) & names, caps
    names = {x.name for x in await EngageToolRig(canary, write_capabilities=["messages"]).tools()}
    assert set(NAMES) <= names


async def test_unlisted_tool_cannot_be_called(canary: str) -> None:
    result = await EngageToolRig(canary, write_capabilities=[]).call("list_conversations", {})
    assert result.is_error


async def test_labels_annotations_and_description(canary: str) -> None:
    tools = {x.name: x for x in await EngageToolRig(canary, write_capabilities=["messages"]).tools()}
    for name in NAMES:
        tool = tools[name]
        assert (tool.title or "").startswith("[EXPERIMENTAL]")
        description = tool.description or ""
        assert description.startswith(EXPERIMENTAL) and READ_ONLY in description
        assert UNTRUSTED_NOTICE in description
        assert "only when the person asks" in description
        assert "20" in description and "reply window" in description
        assert "Advanced Access" in description
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
    schema = tools["list_conversations"].input_schema["properties"]
    assert schema["limit"]["minimum"] == 1 and schema["limit"]["maximum"] == 20
    assert schema["limit"]["default"] == 10
    assert "conversation_id" in tools["read_conversation"].input_schema["required"]


async def test_list_conversations_output(canary: str, fake_graph: respx.MockRouter) -> None:
    _account(fake_graph)
    row = {"id": CONV, "updated_time": "2026-11-20T11:00:00+0000", "messages": {"data": [_them(5)]}}
    route = conversations_list(fake_graph, IG, [row], next_cursor="P2")
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    result = await rig.call("list_conversations", {"limit": 5})
    out = data(result)
    assert route.call_count == 1
    assert out["items"][0]["conversation_id"] == CONV
    assert out["items"][0]["other_username"] == {"untrusted": True, "origin": "username", "text": "fan_one"}
    assert out["next_cursor"] == "P2" and out["untrusted_notice"] == UNTRUSTED_NOTICE
    assert json.loads(result.content[0].text)["items"][0]["conversation_id"] == CONV
    assert OTHER not in result_json(result) and "mid.secret" not in result_json(result)


async def test_read_conversation_output(canary: str, fake_graph: respx.MockRouter) -> None:
    _account(fake_graph)
    thread(fake_graph, CONV, [_them(10, "is it in stock?"), _mine(60, "welcome")])
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    result = await rig.call("read_conversation", {"conversation_id": CONV})
    out = data(result)
    assert out["reply_window"] == "open" and out["window_closes_at"] is not None
    assert [m["from_me"] for m in out["messages"]] == [False, True]
    assert out["messages"][0]["text"] == {"untrusted": True, "origin": "message", "text": "is it in stock?"}
    blob = result_json(result)
    assert OTHER not in blob and IG not in blob.replace(CONV, "") and "mid.secret" not in blob
    assert "attachments" not in blob


async def test_reading_marks_taint_but_failure_does_not(canary: str, fake_graph: respx.MockRouter) -> None:
    _account(fake_graph)
    thread(fake_graph, CONV, [_them(10)])
    fake_graph.get("/v27.0/ZZZ").respond(400, json=error_body(100, 33))
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    bad = await rig.call("read_conversation", {"conversation_id": "ZZZ"})
    assert bad.is_error
    assert not rig.tainted()
    await rig.call("read_conversation", {"conversation_id": CONV})
    assert rig.tainted()


async def test_permission_refusal_becomes_connection_check(canary: str, fake_graph: respx.MockRouter) -> None:
    _account(fake_graph)
    fake_graph.get(f"/v27.0/{IG}/conversations").respond(403, json=error_body(10, None))
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    result = await rig.call("list_conversations", {})
    assert result.is_error
    text = text_of(result)
    assert "instagram_manage_messages" in text and "Allow access to messages" in text
    assert "Page token" in text
    assert t("engage.dm_connection_check", "pt-BR", code=10, subcode="none") != ""


async def test_specific_hints_pass_through(canary: str, fake_graph: respx.MockRouter) -> None:
    _account(fake_graph)
    fake_graph.get(f"/v27.0/{IG}/conversations").respond(400, json=error_body(200, 2534041))
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    text = text_of(await rig.call("list_conversations", {}))
    assert t("fix.dm_access_disabled", "en") in text
    assert "Page token" not in text


async def test_canary_in_message_text_is_redacted(
    canary: str, meta_like_canary: str, fake_graph: respx.MockRouter
) -> None:
    _account(fake_graph)
    texts = hostile_texts(meta_like_canary)
    thread(fake_graph, CONV, [_them(i + 1, x) for i, x in enumerate(texts)])
    rig = EngageToolRig(meta_like_canary, write_capabilities=["messages"])
    out = result_json(await rig.call("read_conversation", {"conversation_id": CONV}))
    assert meta_like_canary not in out and chr(0x202E) not in out


async def test_no_write_request_is_sent(canary: str, get_only_graph: respx.MockRouter) -> None:
    _account(get_only_graph)
    conversations_list(get_only_graph, IG, [{"id": CONV, "updated_time": "2026-11-20T11:00:00+0000"}])
    thread(get_only_graph, CONV, [_them(3)])
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    await rig.call("list_conversations", {})
    await rig.call("read_conversation", {"conversation_id": CONV})
    assert {c.request.method for c in get_only_graph.calls} == {"GET"}
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


def test_no_page_token_path_in_source() -> None:
    from pathlib import Path

    import feedhelm_mcp

    root = Path(feedhelm_mcp.__file__).parent
    for path in root.rglob("*.py"):
        text = path.read_text().lower()
        assert "page_access_token" not in text and "page_token" not in text, path

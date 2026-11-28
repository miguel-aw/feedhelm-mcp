"""Phase 7 tools over the real MCP protocol: what each capability lists, annotations, one auto run each."""

import respx

from tests.fakes.engage_graph import comment_read, dm_send, reply_post
from tests.fakes.engage_tool_rig import EngageToolRig, data
from tests.fakes.publish_graph import IG
from tests.test_engage_dm_window_dry_run import CONV, _them, serve

COMMENT_TOOLS = {
    "set_comments_enabled",
    "reply_to_comment",
    "set_comment_hidden",
    "delete_comment",
    "list_comment_inbox",
    "mark_comment_handled",
}
DM_TOOLS = {"list_conversations", "read_conversation", "send_dm_reply"}
PHASE7_WRITES = {"reply_to_comment", "set_comment_hidden", "delete_comment", "send_dm_reply"}
CID = "17850000001"


async def _names(canary: str, capabilities: list[str]) -> set[str]:
    return {x.name for x in await EngageToolRig(canary, write_capabilities=capabilities).tools()}


async def test_each_capability_lists_exactly_its_phase7_tools(canary: str) -> None:
    base = await _names(canary, [])
    assert len(base) == 12 and not base & (COMMENT_TOOLS | DM_TOOLS)
    assert await _names(canary, ["comments"]) - base == COMMENT_TOOLS
    assert await _names(canary, ["messages"]) - base == DM_TOOLS
    assert await _names(canary, ["publish"]) - base == set()
    assert await _names(canary, ["delete"]) - base == {"delete_media"}  # Phase 6; no Phase 7 tool
    both = await _names(canary, ["comments", "messages"])
    assert both - base == COMMENT_TOOLS | DM_TOOLS


async def test_annotations_of_the_phase7_writes(canary: str) -> None:
    rig = EngageToolRig(canary, write_capabilities=["comments", "messages"])
    tools = {x.name: x for x in await rig.tools()}
    for name in PHASE7_WRITES:
        annotations = tools[name].annotations
        assert annotations is not None, name
        assert annotations.read_only_hint is False and annotations.idempotent_hint is False, name
        assert annotations.destructive_hint is (name == "delete_comment"), name
    for name in ("list_conversations", "read_conversation"):
        annotations = tools[name].annotations
        assert annotations is not None and annotations.read_only_hint is True, name


async def test_an_auto_comment_reply_runs_end_to_end_once(canary: str, fake_graph: respx.MockRouter) -> None:
    comment_read(fake_graph, CID)
    post = reply_post(fake_graph, CID)
    rig = EngageToolRig(canary, write_capabilities=["comments"])
    out = data(await rig.call("reply_to_comment", {"comment_id": CID, "text": "Thank you!"}))
    assert out["status"] == "done" and post.call_count == 1
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]
    assert canary not in "".join(rig.seen)


async def test_an_auto_dm_reply_runs_end_to_end_once(canary: str, fake_graph: respx.MockRouter) -> None:
    serve(fake_graph, [_them(30)])
    post = dm_send(fake_graph, IG)
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    out = data(await rig.call("send_dm_reply", {"conversation_id": CONV, "text": "Thank you!"}))
    assert out["status"] == "done" and post.call_count == 1
    assert post.calls[0].request.url.path.endswith("/messages")
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]
    assert canary not in "".join(rig.seen)

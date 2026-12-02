"""Phase 6 write tools over the real MCP protocol: what each capability lists, and one auto publish."""

from pathlib import Path

import pytest
import respx

from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data

PUBLISH_TOOLS = {
    "publish_image",
    "publish_carousel",
    "continue_publish",
    "publish_reel",
    "publish_reel_file",
    "publish_image_file",
    "publish_carousel_file",
    "publish_story",
    "publish_story_file",
}
CID = "17910000001"
MID = "17920000001"
ARGS = {"image_url": "https://media.example.test/a.jpg", "caption": "End to end", "is_ai_generated": True}


def _rig(canary: str, capabilities: list[str], **kw: object) -> PublishToolRig:
    ports = make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
    return PublishToolRig(canary, ports, with_undo=True, write_capabilities=capabilities, **kw)


async def _names(rig: PublishToolRig) -> set[str]:
    return {tool.name for tool in await rig.tools()}


async def test_capabilities_list_exactly_the_expected_write_tools(canary: str) -> None:
    base = await _names(_rig(canary, []))
    assert len(base) == 12
    assert await _names(_rig(canary, ["publish"])) - base == PUBLISH_TOOLS
    assert await _names(_rig(canary, ["delete"])) - base == {"delete_media"}
    assert await _names(_rig(canary, ["comments"])) - base == {"set_comments_enabled"}
    everything = await _names(_rig(canary, ["publish", "delete", "comments"]))
    assert everything - base == PUBLISH_TOOLS | {"delete_media", "set_comments_enabled"}


async def test_write_tools_are_annotated_as_destructive_writes(canary: str) -> None:
    rig = _rig(canary, ["publish", "delete", "comments"])
    base = await _names(_rig(canary, []))
    for tool in await rig.tools():
        if tool.name in base:
            continue
        assert tool.annotations is not None, tool.name
        assert tool.annotations.read_only_hint is False, tool.name
        # the comment toggle is reversible by design (06-12), every other write is destructive
        assert tool.annotations.destructive_hint is (tool.name != "set_comments_enabled"), tool.name


@pytest.mark.parametrize("capability", ["delete", "comments"])
async def test_other_capabilities_do_not_unlock_publishing(canary: str, capability: str) -> None:
    names = await _names(_rig(canary, [capability]))
    assert not names & PUBLISH_TOOLS


async def test_auto_publish_image_runs_end_to_end_once(canary: str, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="End to end")
    rig = _rig(canary, ["publish"])
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "done" and out["ai_label"] == "true" and out["media_id"] == MID
    assert create.call_count == 1 and publish.call_count == 1
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]
    assert canary not in "".join(rig.seen)


async def test_comments_capability_lists_the_comment_moderation_tools(canary: str) -> None:
    from tests.fakes.engage_tool_rig import EngageToolRig

    base = {t.name for t in await EngageToolRig(canary, write_capabilities=[]).tools()}
    tools = await EngageToolRig(canary, write_capabilities=["comments"]).tools()
    assert {t.name for t in tools} - base == {
        "set_comments_enabled",
        "reply_to_comment",
        "set_comment_hidden",
        "delete_comment",
        "list_comment_inbox",
        "mark_comment_handled",
    }
    destructive = {t.name: t.annotations.destructive_hint for t in tools if t.annotations}
    assert destructive["delete_comment"] is True
    assert destructive["reply_to_comment"] is False and destructive["set_comment_hidden"] is False
    assert not {"edit_comment", "update_comment"} & {t.name for t in tools}


async def test_messages_capability_lists_exactly_the_three_dm_tools(canary: str) -> None:
    from tests.fakes.engage_tool_rig import EngageToolRig

    base = {t.name for t in await EngageToolRig(canary, write_capabilities=[]).tools()}
    assert len(base) == 12
    on = {t.name for t in await EngageToolRig(canary, write_capabilities=["messages"]).tools()}
    assert on - base == {"list_conversations", "read_conversation", "send_dm_reply"}
    assert base - on == set()
    for caps in (["comments"], ["publish", "delete"]):
        other = {t.name for t in await EngageToolRig(canary, write_capabilities=caps).tools()}
        assert not other & {"list_conversations", "read_conversation", "send_dm_reply"}

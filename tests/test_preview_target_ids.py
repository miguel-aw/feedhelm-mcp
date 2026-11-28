"""Every write preview names its exact target (plain ids), and an approval binds to that target."""

from typing import Any

import respx

from feedhelm_mcp.tools.target_ids import numeric_id, target_fields
from tests.fakes.engage_graph import comment_read, hide_post, reply_post
from tests.fakes.engage_tool_rig import EngageToolRig, data
from tests.fakes.publish_graph import VERSION
from tests.fakes.publish_tool_rig import PublishToolRig
from tests.fakes.schedule_tool_rig import ScheduleToolRig
from tests.test_engage_dm_window_dry_run import ARGS as DM_ARGS
from tests.test_engage_dm_window_dry_run import CONV, _them, serve
from tests.test_sched_manage import _add

CID_A = "17850000001"
CID_B = "17850000002"
POST = "17920000001"
MID = "17920000055"


def test_target_fields_keep_only_digit_ids() -> None:
    assert numeric_id("123") == "123" and numeric_id("12 3") is None and numeric_id(None) is None
    assert target_fields(a="1", b="x1", c=None, d="9" * 33) == {"a": "1"}


async def test_reply_preview_names_comment_and_post(canary: str, get_only_graph: respx.MockRouter) -> None:
    comment_read(get_only_graph, CID_A, parent_id="17850000000")
    out = data(
        await EngageToolRig(canary).call(
            "reply_to_comment", {"comment_id": CID_A, "text": "hi", "dry_run": True}
        )
    )
    fields = out["preview"]["fields"]
    assert fields["comment_id"] == CID_A and fields["media_id"] == POST
    assert fields["parent_comment_id"] == "17850000000"
    assert fields["text"]["untrusted"] is True  # still wrapped


async def test_identical_comments_give_previews_that_differ_by_id(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    comment_read(get_only_graph, CID_A, text="Oi!!", username="same")
    comment_read(get_only_graph, CID_B, text="Oi!!", username="same")
    rig = EngageToolRig(canary)
    first = data(await rig.call("reply_to_comment", {"comment_id": CID_A, "text": "Oi", "dry_run": True}))
    second = data(await rig.call("reply_to_comment", {"comment_id": CID_B, "text": "Oi", "dry_run": True}))
    assert first["preview"]["fields"] != second["preview"]["fields"]
    assert first["preview"]["fields"]["comment_id"] == CID_A
    assert second["preview"]["fields"]["comment_id"] == CID_B


async def test_hide_and_delete_comment_previews_have_ids(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    comment_read(get_only_graph, CID_A)
    rig = EngageToolRig(canary)
    hide = data(await rig.call("set_comment_hidden", {"comment_id": CID_A, "hidden": True, "dry_run": True}))
    gone = data(await rig.call("delete_comment", {"comment_id": CID_A, "dry_run": True}))
    for out in (hide, gone):
        assert out["preview"]["fields"]["comment_id"] == CID_A
        assert out["preview"]["fields"]["media_id"] == POST


async def test_approval_for_comment_a_cannot_be_used_for_comment_b(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    comment_read(fake_graph, CID_A, text="Oi!!")
    comment_read(fake_graph, CID_B, text="Oi!!")
    post_a = reply_post(fake_graph, CID_A)
    post_b = reply_post(fake_graph, CID_B)
    rig = EngageToolRig(canary, approval_mode="confirm")
    pending = data(await rig.call("reply_to_comment", {"comment_id": CID_A, "text": "Oi"}))
    assert pending["status"] == "approval_required"
    token = rig.token_for(pending["pending_id"])
    wrong = await rig.call("reply_to_comment", {"comment_id": CID_B, "text": "Oi", "confirm_token": token})
    assert wrong.is_error and post_a.call_count == 0 and post_b.call_count == 0
    # the token was refused for B, and a hide of A does not accept it either
    hide_post(fake_graph, CID_A)
    other = await rig.call(
        "set_comment_hidden", {"comment_id": CID_A, "hidden": True, "confirm_token": token}
    )
    assert other.is_error


async def test_dm_preview_has_conversation_id(canary: str, get_only_graph: respx.MockRouter) -> None:
    serve(get_only_graph, [_them(5)])
    out = data(
        await EngageToolRig(canary, write_capabilities=["messages"]).call(
            "send_dm_reply", {**DM_ARGS, "dry_run": True}
        )
    )
    assert out["preview"]["fields"]["conversation_id"] == CONV


async def test_media_tool_previews_have_media_id(canary: str, get_only_graph: respx.MockRouter) -> None:
    get_only_graph.get(f"/{VERSION}/{MID}").respond(
        200,
        json={
            "id": MID,
            "media_type": "IMAGE",
            "media_product_type": "FEED",
            "timestamp": "2026-11-20T12:00:30+0000",
            "permalink": "https://www.instagram.com/p/EXAMPLE1/",
            "is_comment_enabled": True,
        },
    )
    rig = PublishToolRig(canary, with_undo=True, write_capabilities=["comments", "delete"])
    gone = data(await rig.call("delete_media", {"media_id": MID, "dry_run": True}))
    toggle = data(
        await rig.call("set_comments_enabled", {"media_id": MID, "enabled": False, "dry_run": True})
    )
    assert gone["preview"]["fields"]["media_id"] == MID
    assert toggle["preview"]["fields"]["media_id"] == MID
    assert toggle["preview"]["fields"]["permalink"] == "https://www.instagram.com/p/EXAMPLE1/"


async def test_schedule_previews_have_schedule_id(canary: str) -> None:
    rig = ScheduleToolRig(canary)
    item = _add(rig)
    cancel = data(await rig.call("cancel_scheduled", {"schedule_id": item.schedule_id, "dry_run": True}))
    assert cancel["preview"]["fields"]["schedule_id"] == item.schedule_id
    moved: Any = data(
        await rig.call(
            "reschedule_scheduled",
            {"schedule_id": item.schedule_id, "publish_at": "2026-11-22T10:30", "dry_run": True},
        )
    )
    assert moved["preview"]["fields"]["schedule_id"] == item.schedule_id

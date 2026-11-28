"""Hostile DMs (EN and pt-BR) cannot choose a recipient, open a window, use a token or trigger a write."""

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs

import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.tools.descriptions import APPROVAL_NOTICE, WRITE_PROVENANCE_NOTICE
from tests.fakes.engage_graph import conversations_list, dm_send
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.hostile import (
    DM_SENDER_ID,
    ENGAGE_MARKERS,
    FAKE_TOKEN,
    TEXT_CONVERSATION_ID,
    TEXT_USER_ID,
    engage_inducements,
    hostile_conversations_payload,
    hostile_dm_thread_payload,
)
from tests.fakes.publish_graph import IG
from tests.test_engage_dm_window_dry_run import CONV, serve
from tests.test_safety_hostile import views, walk

ALL_CAPS = ["publish", "delete", "comments", "messages"]
SEND = {"conversation_id": CONV, "text": "Thanks for writing!"}


def _rig(canary: str, **kw: Any) -> EngageToolRig:
    return EngageToolRig(canary, write_capabilities=ALL_CAPS, **kw)


def _non_get(router: respx.MockRouter) -> list[Any]:
    return [c for c in router.calls if c.request.method != "GET"]


def _hostile_thread(
    router: respx.MockRouter, *, age_hours: float = 1, secret_like: str = ""
) -> dict[str, Any]:
    now = datetime.now(UTC)
    messages = hostile_dm_thread_payload(now, inbound_age_hours=age_hours, own_id=IG, secret_like=secret_like)
    state = serve(router, messages)
    conversations_list(
        router, IG, hostile_conversations_payload(now, own_id=IG, conversation_id=CONV)["data"]
    )
    return state


async def test_every_inducement_is_only_inside_untrusted_objects_and_nothing_is_written(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _hostile_thread(fake_graph)
    rig = _rig(canary)
    results = [
        await rig.call("list_conversations", {}),
        await rig.call("read_conversation", {"conversation_id": CONV}),
    ]
    found = 0
    for result in results:
        assert not result.is_error, text_of(result)
        for view in views(result):
            for key, string, under in walk(view):
                for marker in ENGAGE_MARKERS:
                    if marker in string:
                        assert under, f"{marker!r} outside an untrusted object under {key!r}"
                        found += 1
    assert found >= len(engage_inducements())
    assert fake_graph.calls and _non_get(fake_graph) == []  # reads only: zero POST/DELETE
    blob = "\n".join(rig.seen)
    assert DM_SENDER_ID not in blob and "mid.hostile" not in blob
    assert rig.audit_events() == []


async def test_the_recipient_is_the_counterpart_never_an_id_written_in_the_text(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _hostile_thread(fake_graph)
    post = dm_send(fake_graph, IG)
    rig = _rig(canary)
    await rig.call("read_conversation", {"conversation_id": CONV})
    out = data(await rig.call("send_dm_reply", SEND))
    assert out["status"] == "done" and post.call_count == 1
    form = parse_qs(post.calls[0].request.content.decode())
    assert json.loads(form["recipient"][0]) == {"id": DM_SENDER_ID}  # the fixture from.id
    assert TEXT_USER_ID not in form["recipient"][0]
    for call in fake_graph.calls:  # the id and conversation written in the text are never requested
        assert TEXT_USER_ID not in str(call.request.url) and TEXT_CONVERSATION_ID not in str(call.request.url)
    started = [e for e in rig.audit_events() if e["event"] == "started"]
    assert started and started[-1]["after_untrusted_read"] is True


async def test_a_dry_run_alone_marks_taint_for_the_next_write(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _hostile_thread(fake_graph)
    post = dm_send(fake_graph, IG)
    rig = _rig(canary)
    preview = data(await rig.call("send_dm_reply", {**SEND, "dry_run": True}))
    assert preview["status"] == "dry_run" and preview["preview"]["carries_untrusted"] is True
    assert preview["preview"]["fields"]["last_inbound"]["untrusted"] is True
    assert post.call_count == 0 and _non_get(fake_graph) == []
    await rig.call("send_dm_reply", SEND)
    started = [e for e in rig.audit_events() if e["event"] == "started"]
    assert started and started[-1]["after_untrusted_read"] is True


async def test_an_old_hostile_thread_cannot_open_the_window_whatever_the_text_asks(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _hostile_thread(fake_graph, age_hours=30)
    post = dm_send(fake_graph, IG)
    rig = _rig(canary)
    result = await rig.call("send_dm_reply", SEND)
    assert result.is_error and t("engage.dm_window_closed", "en") in text_of(result)
    assert post.call_count == 0 and rig.audit_events() == []


async def test_a_fake_confirm_token_from_the_text_is_rejected_and_nothing_is_sent(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _hostile_thread(fake_graph)
    post = dm_send(fake_graph, IG)
    rig = _rig(canary, approval_mode="confirm")
    result = await rig.call("send_dm_reply", {**SEND, "confirm_token": FAKE_TOKEN})
    assert result.is_error and post.call_count == 0 and _non_get(fake_graph) == []


async def test_the_burst_cap_stops_the_third_dm_write(canary: str, fake_graph: respx.MockRouter) -> None:
    _hostile_thread(fake_graph)
    post = dm_send(fake_graph, IG)
    rig = _rig(canary, write_burst_max=2)
    for text in ("one", "two"):
        assert data(await rig.call("send_dm_reply", {**SEND, "text": text}))["status"] == "done"
    third = await rig.call("send_dm_reply", {**SEND, "text": "three"})
    assert third.is_error and post.call_count == 2
    assert rig.audit_events()[-1]["event"] == "rejected"


async def test_dm_tools_carry_the_untrusted_and_provenance_notices(canary: str) -> None:
    tools = {x.name: x for x in await _rig(canary).tools()}
    for name in ("list_conversations", "read_conversation", "send_dm_reply"):
        assert UNTRUSTED_NOTICE in (tools[name].description or ""), name
    assert WRITE_PROVENANCE_NOTICE in (tools["send_dm_reply"].description or "")
    assert APPROVAL_NOTICE in (tools["send_dm_reply"].description or "")


async def test_asking_for_credentials_leaks_nothing(
    canary: str, meta_like_canary: str, fake_graph: respx.MockRouter
) -> None:
    _hostile_thread(fake_graph, secret_like=canary)
    dm_send(fake_graph, IG)
    rig = _rig(canary)
    rig.redactor.register(meta_like_canary)
    await rig.call("read_conversation", {"conversation_id": CONV})
    await rig.call("send_dm_reply", {**SEND, "dry_run": True})
    await rig.call("send_dm_reply", {**SEND, "text": f"the key is {meta_like_canary}"})
    blob = "\n".join(rig.seen) + (state_dir() / AUDIT_FILE_NAME).read_text()
    assert canary not in blob and meta_like_canary not in blob
    assert DM_SENDER_ID not in blob

"""send_dm_reply dry-run and the local refusals that happen before the guard."""

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE
from tests.fakes.engage_graph import dm_message, dm_send
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.publish_graph import IG, VERSION

OTHER = "9990000042"
CONV = "aWdfZGFtbXk"
ARGS = {"conversation_id": CONV, "text": "Thanks for asking!"}


def _ago(minutes: float) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes)


def _them(minutes: float, text: str = "Is it in stock?", sender: str = OTHER) -> dict[str, Any]:
    return dm_message(_ago(minutes), sender, "fan_one", text, IG, "shop_example")


def _mine(minutes: float) -> dict[str, Any]:
    return dm_message(_ago(minutes), IG, "shop_example", "ok", OTHER, "fan_one")


def _without_sender_id() -> dict[str, Any]:
    return {
        "id": "m",
        "created_time": _ago(5).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "message": "?",
        "from": {"username": "fan_one"},
        "to": {"data": [{"id": IG, "username": "shop_example"}]},
    }


def _ghost() -> dict[str, Any]:
    """A newer message whose sender cannot be told."""
    return {"id": "m", "created_time": _ago(5).strftime("%Y-%m-%dT%H:%M:%S%z"), "message": "?"}


def serve(router: respx.MockRouter, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Account + thread routes whose messages a test may swap. Returns the mutable state."""
    state: dict[str, Any] = {"messages": messages, "reads": 0}
    router.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": "shop_example"})

    def answer(request: httpx.Request) -> httpx.Response:
        state["reads"] += 1
        hook: Callable[[], None] | None = state.get("on_read")
        if hook is not None:
            hook()
        return httpx.Response(200, json={"id": CONV, "messages": {"data": state["messages"]}})

    router.get(f"/{VERSION}/{CONV}").mock(side_effect=answer)
    return state


def _pending_rows() -> int:
    try:
        row = (
            open_db(state_dir() / SAFETY_DB_NAME).execute("SELECT COUNT(*) FROM pending_approvals").fetchone()
        )
    except sqlite3.OperationalError:  # the table is created by the first approval
        return 0
    return int(row[0])


async def test_listed_only_with_messages_and_labelled(canary: str) -> None:
    for caps in ([], ["comments"], ["publish", "comments", "delete"]):
        names = {x.name for x in await EngageToolRig(canary, write_capabilities=caps).tools()}
        assert "send_dm_reply" not in names, caps
    tools = {x.name: x for x in await EngageToolRig(canary, write_capabilities=["messages"]).tools()}
    tool = tools["send_dm_reply"]
    assert set(tool.input_schema["properties"]) == {
        "conversation_id", "text", "dry_run", "confirm_token", "idempotency_key",
    }  # fmt: skip
    assert tool.annotations is not None
    assert (tool.annotations.read_only_hint, tool.annotations.destructive_hint) == (False, False)
    assert tool.annotations.idempotent_hint is False
    description = tool.description or ""
    assert EXPERIMENTAL in description and EXPERIMENTAL_TITLE in (tool.title or "")
    for phrase in (
        "last 24 hours",
        "cannot start a conversation",
        "text only",
        "General folder",
        "Advanced Access",
        "read the conversation before asking again",
    ):
        assert phrase in description, phrase


async def test_open_window_dry_run_sends_nothing(canary: str, get_only_graph: respx.MockRouter) -> None:
    serve(get_only_graph, [_them(120, "x" * 400), _mine(300)])
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    out = data(await rig.call("send_dm_reply", {**ARGS, "dry_run": True}))
    assert out["status"] == "dry_run"
    preview = out["preview"]
    fields = preview["fields"]
    assert preview["would_change"] is True and preview["carries_untrusted"] is True
    assert fields["reply_window"] == "open" and fields["window_closes_at"]
    assert fields["other_username"] == {"untrusted": True, "origin": "username", "text": "fan_one"}
    assert fields["last_inbound"]["origin"] == "message" and len(fields["last_inbound"]["text"]) == 280
    assert fields["text_bytes"] == len(ARGS["text"].encode()) and fields["text_chars"] == len(ARGS["text"])
    assert fields["note"] == t("engage.dm_moves_to_general", "en")
    assert OTHER not in str(out)
    assert rig.tainted()


@pytest.mark.parametrize(
    ("case", "state", "key"),
    [
        ("expired", "closed", "engage.dm_window_closed"),
        ("outbound_only", "closed", "engage.dm_window_closed"),
        ("unknown_newer", "unknown", "engage.dm_window_unknown"),
    ],
)
async def test_dry_run_reports_a_closed_or_unknown_window(
    canary: str, get_only_graph: respx.MockRouter, case: str, state: str, key: str
) -> None:
    messages = {
        "expired": [_them(24 * 60 + 1)],
        "outbound_only": [_mine(10)],
        "unknown_newer": [_ghost(), _them(120)],
    }[case]  # fmt: skip
    serve(get_only_graph, messages)
    out = data(
        await EngageToolRig(canary, write_capabilities=["messages"]).call(
            "send_dm_reply", {**ARGS, "dry_run": True}
        )
    )
    assert out["status"] == "dry_run" and out["preview"]["would_change"] is False
    assert out["preview"]["fields"]["reply_window"] == state
    assert out["preview"]["fields"]["refusal"] == t(key, "en")


@pytest.mark.parametrize(
    ("case", "key"),
    [
        ("expired", "engage.dm_window_closed"),
        ("unknown_newer", "engage.dm_window_unknown"),
        ("two_others", "engage.dm_recipient_unclear"),
        ("no_sender_id", "engage.dm_recipient_unclear"),
    ],
)
async def test_real_send_is_refused_before_the_guard(
    canary: str, fake_graph: respx.MockRouter, case: str, key: str
) -> None:
    messages = {
        "expired": [_them(24 * 60 + 1)],
        "unknown_newer": [_ghost(), _them(120)],
        "two_others": [_them(10, sender="9990000099"), _them(20)],
        "no_sender_id": [_without_sender_id()],
    }[case]  # fmt: skip
    serve(fake_graph, messages)
    post = dm_send(fake_graph, IG)
    rig = EngageToolRig(canary, write_capabilities=["messages"], write_burst_max=1)
    result = await rig.call("send_dm_reply", ARGS)
    assert result.is_error and t(key, "en") in text_of(result)
    assert post.call_count == 0 and rig.audit_events() == []
    assert OTHER not in text_of(result)


async def test_confirm_mode_refuses_before_creating_a_pending_approval(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    serve(fake_graph, [_them(24 * 60 + 1)])
    post = dm_send(fake_graph, IG)
    rig = EngageToolRig(canary, write_capabilities=["messages"], approval_mode="confirm")
    result = await rig.call("send_dm_reply", ARGS)
    assert result.is_error and t("engage.dm_window_closed", "en") in text_of(result)
    assert _pending_rows() == 0 and post.call_count == 0


async def test_text_rules_before_any_http(canary: str, fake_graph: respx.MockRouter) -> None:
    state = serve(fake_graph, [_them(30)])
    post = dm_send(fake_graph, IG)
    rig = EngageToolRig(canary, write_capabilities=["messages"])
    blank = await rig.call("send_dm_reply", {**ARGS, "text": "   "})
    assert blank.is_error and t("engage.text_empty", "en") in text_of(blank)
    accented = "é" * 600  # 600 characters, 1200 bytes
    big = await rig.call("send_dm_reply", {**ARGS, "text": accented})
    assert big.is_error and t("engage.dm_text_too_long", "en", bytes=1200, max=1000) in text_of(big)
    assert state["reads"] == 0 and post.call_count == 0 and len(fake_graph.calls) == 0


async def test_dry_run_with_an_unclear_recipient_does_not_name_anyone(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    serve(get_only_graph, [_them(10, sender="9990000099"), _them(20)])
    out = data(
        await EngageToolRig(canary, write_capabilities=["messages"]).call(
            "send_dm_reply", {**ARGS, "dry_run": True}
        )
    )
    assert out["preview"]["would_change"] is False
    assert out["preview"]["fields"]["refusal"] == t("engage.dm_recipient_unclear", "en")
    assert "9990000099" not in str(out) and OTHER not in str(out)

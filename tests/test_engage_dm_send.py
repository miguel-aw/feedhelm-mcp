"""send_dm_reply real sends: one POST, recheck right before it, no retries, no recipient leaks."""

import json
from typing import Any
from urllib.parse import parse_qs

import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.store import SAFETY_DB_NAME
from tests.fakes.engage_graph import dm_send, dm_send_fails, dm_send_timeout
from tests.fakes.engage_tool_rig import EngageToolRig, data, text_of
from tests.fakes.publish_graph import IG
from tests.test_engage_dm_window_dry_run import CONV, OTHER, _mine, _them, serve

ARGS = {"conversation_id": CONV, "text": "Sim, temos! Obrigada pela pergunta."}
DAY = 25 * 3600.0


def _rig(canary: str, **overrides: Any) -> EngageToolRig:
    return EngageToolRig(canary, write_capabilities=["messages"], **overrides)


def _events(rig: EngageToolRig, name: str) -> list[dict[str, Any]]:
    return [e for e in rig.audit_events() if e["event"] == name]


async def test_one_post_with_compact_json_fields(canary: str, fake_graph: respx.MockRouter) -> None:
    serve(fake_graph, [_them(30), _mine(90)])
    post = dm_send(fake_graph, IG)
    out = data(await _rig(canary).call("send_dm_reply", ARGS))
    assert out["status"] == "done" and out["result_id"] == CONV
    assert post.call_count == 1
    form = parse_qs(post.calls[0].request.content.decode())
    assert json.loads(form["recipient"][0]) == {"id": OTHER}
    assert form["recipient"][0] == '{"id":"' + OTHER + '"}'
    assert form["message"][0] == '{"text":"' + ARGS["text"] + '"}'  # accents stay as they are
    assert "mid.sent0001" not in str(out) and OTHER not in str(out)


async def test_instagram_login_host_uses_me(canary: str) -> None:
    with respx.mock(base_url="https://graph.instagram.com", assert_all_called=False) as router:
        serve(router, [_them(30)])
        post = dm_send(router, "me")
        rig = _rig(canary, graph_host="graph.instagram.com")
        out = data(await rig.call("send_dm_reply", ARGS))
        assert out["status"] == "done" and post.call_count == 1
        assert post.calls[0].request.url.path.endswith("/me/messages")


async def test_thread_is_read_again_after_the_started_entry(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    state = serve(fake_graph, [_them(30)])
    dm_send(fake_graph, IG)
    rig = _rig(canary)
    seen: list[int] = []
    state["on_read"] = lambda: seen.append(len(_events(rig, "started")))
    await rig.call("send_dm_reply", ARGS)
    assert state["reads"] == 2 and seen == [0, 1]


async def test_window_closed_at_recheck_is_failed_and_sends_nothing(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    state = serve(fake_graph, [_them(30)])
    post = dm_send(fake_graph, IG)
    rig = _rig(canary)

    def age() -> None:
        if state["reads"] == 1:  # time passes after the first read; the recheck takes its own clock
            rig.now_offset = DAY

    state["on_read"] = age
    result = await rig.call("send_dm_reply", ARGS)
    assert result.is_error and t("engage.dm_window_closed", "en") in text_of(result)
    assert post.call_count == 0
    assert [e["event"] for e in rig.audit_events()] == ["started", "failed"]
    assert _events(rig, "failed")[0]["error_kind"] == "refused_before_send"


async def test_recipient_changed_at_recheck(canary: str, fake_graph: respx.MockRouter) -> None:
    state = serve(fake_graph, [_them(30)])
    post = dm_send(fake_graph, IG)
    rig = _rig(canary)

    def swap() -> None:
        if state["reads"] == 2:
            state["messages"] = [_them(20, sender="9990000077")]

    state["on_read"] = swap
    result = await rig.call("send_dm_reply", ARGS)
    assert result.is_error and t("engage.dm_recipient_changed", "en") in text_of(result)
    assert post.call_count == 0 and _events(rig, "failed")[0]["error_kind"] == "refused_before_send"
    assert "9990000077" not in text_of(result) + str(rig.audit_events())


async def test_answer_without_message_id_is_unknown_and_resend_is_a_duplicate(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    serve(fake_graph, [_them(30)])
    post = dm_send(fake_graph, IG, answer={"recipient_id": OTHER})
    rig = _rig(canary)
    first = await rig.call("send_dm_reply", ARGS)
    assert first.is_error and t("write.outcome_unknown", "en") in text_of(first)
    second = data(await rig.call("send_dm_reply", ARGS))
    assert second["status"] == "duplicate" and post.call_count == 1


async def test_a_timeout_is_unknown_and_never_retried(canary: str, fake_graph: respx.MockRouter) -> None:
    serve(fake_graph, [_them(30)])
    post = dm_send_timeout(fake_graph, IG)
    rig = _rig(canary)
    assert (await rig.call("send_dm_reply", ARGS)).is_error
    assert post.call_count == 1
    again = data(await rig.call("send_dm_reply", ARGS))
    assert again["status"] == "duplicate" and post.call_count == 1


async def test_meta_refusals_are_failed_plain_and_not_retried(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    for code, sub, key in (
        (10, 2534022, "fix.dm_window_closed"),
        (551, None, "fix.dm_recipient_unavailable"),
        (613, 2018338, "fix.dm_spam_pattern"),
    ):
        with respx.mock(base_url="https://graph.facebook.com", assert_all_called=False) as router:
            serve(router, [_them(30)])
            post = dm_send_fails(router, IG, code, sub)
            rig = _rig(canary + str(code))
            result = await rig.call("send_dm_reply", ARGS)
            assert result.is_error and t(key, "en") in text_of(result), key
            assert post.call_count == 1, key
            assert _events(rig, "failed"), key


async def test_audit_and_state_hold_the_conversation_and_text_but_never_the_recipient(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    serve(fake_graph, [_them(30)])
    dm_send(fake_graph, IG)
    rig = _rig(canary)
    await rig.call("send_dm_reply", ARGS)
    audit = (state_dir() / AUDIT_FILE_NAME).read_text()
    assert CONV in audit and OTHER not in audit
    assert OTHER.encode() not in (state_dir() / SAFETY_DB_NAME).read_bytes()
    assert OTHER not in "\n".join(rig.seen) and canary not in audit


async def test_capability_off_means_not_listed_and_not_callable(canary: str) -> None:
    rig = EngageToolRig(canary, write_capabilities=["comments"])
    assert "send_dm_reply" not in {x.name for x in await rig.tools()}
    assert (await rig.call("send_dm_reply", ARGS)).is_error


async def test_cap_accounting_of_refusals(canary: str, fake_graph: respx.MockRouter) -> None:
    state = serve(fake_graph, [_them(24 * 60 + 1)])
    post = dm_send(fake_graph, IG)
    rig = _rig(canary, write_burst_max=2)
    # pre-guard refusals: closed window, unclear recipient, text too long -> no entry, no cap used
    assert (await rig.call("send_dm_reply", ARGS)).is_error
    state["messages"] = [_them(10, sender="9990000099"), _them(20)]
    assert (await rig.call("send_dm_reply", ARGS)).is_error
    assert (await rig.call("send_dm_reply", {**ARGS, "text": "é" * 600})).is_error
    assert rig.audit_events() == []
    # a recheck refusal has started, so it counts once and is followed by a terminal failed entry
    state["messages"] = [_them(30)]

    first_reads = state["reads"]

    def age() -> None:
        if state["reads"] == first_reads + 1:  # time passes after the pre-guard read of this send
            rig.now_offset = DAY

    state["on_read"] = age
    refused = await rig.call("send_dm_reply", {**ARGS, "text": "one"})
    assert refused.is_error and [e["event"] for e in rig.audit_events()] == ["started", "failed"]
    rig.now_offset = 0.0
    state["on_read"] = None
    sent = data(await rig.call("send_dm_reply", {**ARGS, "text": "two"}))
    assert sent["status"] == "done" and post.call_count == 1
    third = await rig.call("send_dm_reply", {**ARGS, "text": "three"})  # burst of 2 is used up
    assert third.is_error and post.call_count == 1
    assert len(_events(rig, "started")) == 2

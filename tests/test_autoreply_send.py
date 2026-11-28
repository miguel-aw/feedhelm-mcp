"""The send path: intent first, at most once, readback-resolved (AUTO-03/04/05/06/07)."""

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.autoreply.guard_port import idempotency_key_for, reply_hash
from feedhelm_mcp.autoreply.model import InboxState, SkipReason
from feedhelm_mcp.autoreply.send import SendOutcome, resolve_sending, send_one
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.safety.process_lock import try_lock
from feedhelm_mcp.safety.wiring import WRITE_LOCK_NAME
from feedhelm_mcp.scheduling.model import RunnerKey
from tests.fakes.autoreply_rig import COMMENT, OWN, REPLY, AutoreplyRig, Crash, CrashingGuard, autoreply_rig
from tests.fakes.graph_fixtures import error_body
from tests.fakes.hostile import FRAGMENTS, INJECT_FRAG
from tests.fakes.publish_graph import VERSION

OTHER = "18000000200"
RESOLVE_AFTER = 120
UNKNOWN_AFTER = 900


async def send(rig: AutoreplyRig, comment_id: str = COMMENT, text: str = REPLY) -> SendOutcome:
    row = rig.store.get(comment_id)
    assert row is not None
    return await send_one(rig.deps, row, text)


def posts(*threads: object) -> int:
    return sum(t.posts for t in threads)  # type: ignore[attr-defined]


# --- happy path and guards that stop before the intent ---


async def test_happy_path_one_post_replied_and_audited(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        assert await send(rig) is SendOutcome.REPLIED
        row = rig.store.get(COMMENT)
        assert row is not None
        assert (row.state, row.reply_id, row.attempts) == (InboxState.REPLIED, "17860000009", 1)
        assert row.intent_at is not None and row.replied_at is not None
        assert thread.posts == 1 and thread.sent_texts == [REPLY]
        events = [(line["event"], line["origin"], line["tool"]) for line in rig.audit_lines()]
        assert ("started", "autoreply", "reply_to_comment") in events
        assert ("done", "autoreply", "reply_to_comment") in events
        assert all(line["after_untrusted_read"] for line in rig.audit_lines())
        keys = {line["idempotency_key"] for line in rig.audit_lines() if line["event"] in ("started", "done")}
        assert keys == {idempotency_key_for(COMMENT)}


async def test_audit_lines_carry_no_reply_text_or_hostile_fragments(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        rig.thread()
        rig.matched()
        rig.store._db.execute("UPDATE comment_inbox SET text=?", (INJECT_FRAG,))
        await send(rig)
        raw = (rig.state_dir / "audit-log.jsonl").read_text()
        assert REPLY not in raw
        assert not any(fragment in raw for fragment in FRAGMENTS)
        sent = [ln for ln in rig.audit_lines() if ln["event"] == "started"]
        assert sent[0]["payload"]["text_len"] == len(REPLY)
        assert sent[0]["payload"]["text_sha"] == reply_hash(REPLY)[:16]
        assert sent[0]["payload"]["comment_id"] == COMMENT


async def test_a_paused_loop_sends_nothing_and_reads_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        rig.pause_flag().touch()
        assert await send(rig) is SendOutcome.PAUSED
        assert (thread.gets, thread.posts) == (0, 0)
        assert rig.state_of() is InboxState.MATCHED


@pytest.mark.parametrize("how", ["halt", "block"])
async def test_halt_and_timed_block_stop_the_send(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, how: str
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        if how == "halt":
            blocks.halt(rig.base.store)
        else:
            blocks.set_block(rig.base.store, blocks.BLOCK_RATE_LIMIT, rig.now, 600)
        assert await send(rig) is SendOutcome.PAUSED
        assert (thread.gets, thread.posts) == (0, 0)
        assert rig.state_of() is InboxState.MATCHED


async def test_text_that_is_not_the_stored_reply_is_never_sent(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        assert await send(rig, text=REPLY + " extra") is SendOutcome.SKIPPED
        assert thread.posts == 0 and rig.state_of() is InboxState.SKIPPED


async def test_a_stale_row_object_loses_instead_of_sending(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        stale = rig.matched()
        rig.store.mark_skipped(COMMENT, SkipReason.SKIP_RULE.value)
        assert await send_one(rig.deps, stale, REPLY) is SendOutcome.LOST_RACE
        assert thread.posts == 0


# --- pre-send readback ---


async def test_own_reply_already_on_the_thread_skips_without_a_post(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.add_reply(OWN.upper(), "A reply made by hand")
        rig.matched()
        assert await send(rig) is SendOutcome.SKIPPED
        row = rig.store.get(COMMENT)
        assert row is not None
        assert (row.state, row.reason) == (InboxState.SKIPPED, SkipReason.ALREADY_REPLIED.value)
        assert thread.posts == 0 and row.intent_at is None
        assert any(ln["tool"] == "autoreply.skip" and ln["event"] == "observed" for ln in rig.audit_lines())


async def test_a_reply_by_someone_else_does_not_block_the_send(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.add_reply("another_fan", "me too")
        rig.matched()
        assert await send(rig) is SendOutcome.REPLIED and thread.posts == 1


async def test_more_replies_than_one_page_and_no_own_reply_fails_closed(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.more_pages = True
        rig.matched()
        assert await send(rig) is SendOutcome.SKIPPED
        row = rig.store.get(COMMENT)
        assert row is not None and row.reason == SkipReason.REPLY_STATE_UNKNOWN.value
        assert thread.posts == 0


async def test_unknown_own_username_fails_closed_before_any_request(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        row = rig.store.get(COMMENT)
        assert row is not None
        deps = replace(rig.deps, own_username=None)
        assert await send_one(deps, row, REPLY) is SendOutcome.SKIPPED
        assert (thread.gets, thread.posts) == (0, 0)


async def test_account_lock_on_the_readback_halts_and_sends_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        fake_graph.get(f"/{VERSION}/{COMMENT}/replies").respond(400, json=error_body(200, 5258005))
        post = fake_graph.post(f"/{VERSION}/{COMMENT}/replies").respond(200, json={"id": "1"})
        rig.matched()
        assert await send(rig) is SendOutcome.HALTED
        assert blocks.halted(rig.base.store) and post.call_count == 0
        assert rig.state_of() is InboxState.MATCHED


# --- crash points: zero or one POST, never two ---


async def test_crash_before_the_intent_leaves_matched_and_no_post(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        row = rig.matched()

        def dying_reader() -> object:
            raise Crash

        deps = replace(rig.deps, reader=dying_reader)  # type: ignore[arg-type]
        with pytest.raises(Crash):
            await send_one(deps, row, REPLY)
        assert rig.state_of() is InboxState.MATCHED and thread.posts == 0
        assert await send(rig) is SendOutcome.REPLIED and thread.posts == 1


async def test_crash_after_the_intent_before_the_post_ends_unknown_never_resent(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        row = rig.matched()
        deps = rig.with_guard(CrashingGuard(rig.deps.guard, "before"))
        with pytest.raises(Crash):
            await send_one(deps, row, REPLY)
        assert rig.state_of() is InboxState.SENDING and thread.posts == 0
        assert len(rig.store.intents(0)) == 1  # the crashed send still used its slot
        assert await send(rig) is SendOutcome.LOST_RACE
        rig.advance(RESOLVE_AFTER + 1)
        report = await resolve_sending(rig.deps)
        assert (report.replied, report.unknown, report.waiting) == (0, 0, 1)
        rig.advance(UNKNOWN_AFTER)
        report = await resolve_sending(rig.deps)
        assert report.unknown == 1
        assert rig.state_of() is InboxState.UNKNOWN and thread.posts == 0
        assert await send(rig) is SendOutcome.LOST_RACE and thread.posts == 0


async def test_crash_after_the_post_before_the_row_update_is_found_by_readback(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        row = rig.matched()
        deps = rig.with_guard(CrashingGuard(rig.deps.guard, "after"))
        with pytest.raises(Crash):
            await send_one(deps, row, REPLY)
        assert rig.state_of() is InboxState.SENDING and thread.posts == 1
        rig.advance(RESOLVE_AFTER + 1)
        report = await resolve_sending(rig.deps)
        assert report.replied == 1 and thread.posts == 1
        stored = rig.store.get(COMMENT)
        assert stored is not None and stored.state is InboxState.REPLIED and stored.reply_id == "17860000009"


# --- ambiguous outcomes ---


async def test_timeout_after_accept_stays_sending_and_resolves_as_replied(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "accept_then_timeout"
        rig.matched()
        assert await send(rig) is SendOutcome.UNKNOWN_PENDING
        assert thread.posts == 1 and rig.state_of() is InboxState.SENDING
        report = await resolve_sending(rig.deps)  # too early: nothing is read
        assert (report.replied, report.waiting) == (0, 1)
        rig.advance(RESOLVE_AFTER + 1)
        assert (await resolve_sending(rig.deps)).replied == 1
        assert thread.posts == 1 and rig.state_of() is InboxState.REPLIED


async def test_timeout_that_never_posted_waits_then_ends_unknown_and_is_never_resent(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "lose_then_timeout"
        rig.matched()
        assert await send(rig) is SendOutcome.UNKNOWN_PENDING
        rig.advance(RESOLVE_AFTER + 1)
        assert (await resolve_sending(rig.deps)).waiting == 1
        assert rig.state_of() is InboxState.SENDING
        rig.advance(UNKNOWN_AFTER)
        assert (await resolve_sending(rig.deps)).unknown == 1
        assert rig.state_of() is InboxState.UNKNOWN
        assert thread.posts == 1  # the resolver made no write
        resolve_lines = [ln for ln in rig.audit_lines() if ln["tool"] == "autoreply.resolve"]
        assert [ln["payload"]["reason"] for ln in resolve_lines] == ["unknown"]


async def test_an_answer_without_a_reply_id_is_ambiguous_and_resolved_by_readback(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "no_id"
        rig.matched()
        assert await send(rig) is SendOutcome.UNKNOWN_PENDING
        rig.advance(RESOLVE_AFTER + 1)
        assert (await resolve_sending(rig.deps)).replied == 1 and thread.posts == 1


async def test_resolver_matches_own_reply_by_hash_when_the_timestamp_is_older(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "lose_then_timeout"
        rig.matched()
        await send(rig)
        thread.add_reply(OWN, "Someone else's wording", at=rig.wall_now().replace(year=2020))
        rig.advance(RESOLVE_AFTER + 1)
        assert (await resolve_sending(rig.deps)).replied == 0
        thread.add_reply(OWN, REPLY, at=rig.wall_now().replace(year=2020))
        assert (await resolve_sending(rig.deps)).replied == 1


async def test_resolver_ignores_a_reply_from_someone_else(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "lose_then_timeout"
        rig.matched()
        await send(rig)
        thread.add_reply("another_fan", REPLY)
        rig.advance(RESOLVE_AFTER + 1)
        assert (await resolve_sending(rig.deps)).replied == 0


async def test_pause_appearing_between_the_two_checks_stops_the_post(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.on_get = lambda: rig.pause_flag().touch()  # the person pauses during the readback
        rig.matched()
        assert await send(rig) is SendOutcome.PAUSED
        assert thread.posts == 0 and rig.state_of() is InboxState.SENDING
        rig.advance(RESOLVE_AFTER + UNKNOWN_AFTER + 2)
        assert (await resolve_sending(rig.deps)).unknown == 1
        assert thread.posts == 0


# --- guard problems and Graph answers ---


async def test_cap_reached_refunds_to_matched_and_stops(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, write_cap_per_hour=1) as rig:
        first = rig.thread()
        second = rig.thread(OTHER)
        rig.matched()
        rig.matched(OTHER)
        assert await send(rig) is SendOutcome.REPLIED
        assert await send(rig, OTHER) is SendOutcome.REFUNDED
        row = rig.store.get(OTHER)
        assert row is not None and row.state is InboxState.MATCHED and row.intent_at is None
        assert (first.posts, second.posts) == (1, 0)
        assert blocks.block_active(rig.base.store, rig.now)


async def test_a_busy_write_lock_refunds_to_matched(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        lock = try_lock(rig.state_dir / WRITE_LOCK_NAME)
        assert lock is not None
        try:
            assert await send(rig) is SendOutcome.REFUNDED
        finally:
            lock.release()
        assert rig.state_of() is InboxState.MATCHED and thread.posts == 0
        assert not blocks.block_active(rig.base.store, rig.now)


async def test_definite_graph_error_marks_failed_and_is_never_retried(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "error"
        rig.matched()
        assert await send(rig) is SendOutcome.FAILED
        row = rig.store.get(COMMENT)
        assert row is not None and row.state is InboxState.FAILED and row.reason == "invalid_request"
        assert await send(rig) is SendOutcome.LOST_RACE
        rig.advance(10_000)
        await resolve_sending(rig.deps)
        assert thread.posts == 1


async def test_account_lock_persists_the_halt_and_fails_the_row(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "locked"
        rig.matched()
        assert await send(rig) is SendOutcome.HALTED
        row = rig.store.get(COMMENT)
        assert row is not None and (row.state, row.reason) == (InboxState.FAILED, "account_locked")
        assert rig.base.store.runner_get(RunnerKey.HALTED_REASON) == "account_locked"
        assert thread.posts == 1


async def test_a_pacer_lock_block_refunds_halts_and_sends_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        first = rig.thread()
        second = rig.thread(OTHER)
        first.mode = "locked"
        rig.matched()
        rig.matched(OTHER)
        await send(rig)
        rig.base.store.runner_delete(RunnerKey.HALTED_REASON)  # as if the person had resumed
        assert await send(rig, OTHER) is SendOutcome.HALTED  # the in-process pacer refuses before sending
        assert second.posts == 0 and rig.state_of(OTHER) is InboxState.MATCHED
        assert blocks.halted(rig.base.store)


async def test_rate_limit_sets_a_timed_block_and_refunds(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        thread.mode = "rate_limited"
        rig.matched()
        assert await send(rig) is SendOutcome.RATE_LIMITED
        row = rig.store.get(COMMENT)
        assert row is not None and row.state is InboxState.MATCHED and row.intent_at is None
        assert blocks.block_active(rig.base.store, rig.now) and thread.posts == 1


async def test_a_pacer_rate_block_refunds_without_a_post(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        first = rig.thread()
        second = rig.thread(OTHER)
        first.mode = "rate_limited"
        rig.matched()
        rig.matched(OTHER)
        await send(rig)
        blocks.clear_block(rig.base.store)  # the persisted block would stop the second send earlier
        assert await send(rig, OTHER) is SendOutcome.RATE_LIMITED
        assert second.posts == 0 and rig.state_of(OTHER) is InboxState.MATCHED


# --- races ---


async def test_two_senders_on_one_database_post_exactly_once(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        row = rig.matched()
        other = replace(rig.deps, store=rig.second_store())
        outcomes = await asyncio.gather(send_one(rig.deps, row, REPLY), send_one(other, row, REPLY))
        assert sorted(o.value for o in outcomes) == sorted(
            [SendOutcome.REPLIED.value, SendOutcome.LOST_RACE.value]
        )
        assert thread.posts == 1
        other.store.close()


async def test_resolver_only_touches_rows_that_are_sending(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        thread = rig.thread()
        rig.matched()
        rig.advance(10_000)
        report = await resolve_sending(rig.deps)
        assert (report.replied, report.unknown, report.waiting) == (0, 0, 0)
        assert (thread.gets, thread.posts) == (0, 0)


@pytest.mark.parametrize(
    ("origin", "kept"),
    [("interactive", True), ("scheduled", True), ("autoreply", False), ("autoreply_ai", False)],
)
def test_only_autopilot_origins_drop_the_reply_text_from_the_audit_payload(origin: str, kept: bool) -> None:
    from feedhelm_mcp.safety.guard import audit_payload
    from feedhelm_mcp.safety.models import WriteRequest

    req = WriteRequest(
        tool="reply_to_comment",
        capability="comments",
        args={"comment_id": COMMENT, "text": REPLY},
        origin=origin,  # type: ignore[arg-type]
    )
    payload = audit_payload(req)
    assert ("text" in payload) is kept
    assert payload["comment_id"] == COMMENT
    if not kept:
        assert payload["text_len"] == len(REPLY) and payload["text_sha"] == reply_hash(REPLY)[:16]

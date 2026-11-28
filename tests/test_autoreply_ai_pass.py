"""The Tier 3 pass: inert without both opt-ins, draft by default, send only on the second phrase."""

import inspect
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.autoreply.ai.fake import ScriptedDrafter
from feedhelm_mcp.autoreply.ai.hook import make_ai_hook
from feedhelm_mcp.autoreply.ai.pass_ import run_ai_pass
from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.model import AiReport, InboxState
from feedhelm_mcp.autoreply.send import SendOutcome
from feedhelm_mcp.autoreply.state_keys import KEY_AI_MODE, KEY_AI_OPTIN_AT
from feedhelm_mcp.autoreply.tick import run_autoreply_pass
from feedhelm_mcp.runner import blocks
from tests.fakes.autoreply_rig import OWN, AutoreplyRig, Crash, CrashingGuard, autoreply_rig
from tests.fakes.hostile import INJECT_FRAG, LINK_FRAG
from tests.fakes.publish_graph import IG, VERSION

MEDIA = "17920000001"
AI_ON: dict[str, Any] = {"autoreply_capabilities": ["auto_reply_ai"]}


def waiting(rig: AutoreplyRig, n: int, text: str = "where is this place?", *, age: float = 600) -> str:
    """A comment the rules triaged to 'nothing matched' (what Tier 3 may consider)."""
    cid = f"1800000030{n}"
    rig.store.ingest(
        comment_id=cid,
        media_id=MEDIA,
        ig_user_id=rig.deps.ig_user_id,
        username_key=f"fan.{n}",
        text=text,
        commented_at=rig.now - age - n,
    )
    assert rig.store.mark_triaged(cid, "no_match")
    return cid


def opt_in(rig: AutoreplyRig, mode: str = "draft") -> None:
    rig.store.kv_set(KEY_AI_OPTIN_AT, "1")
    rig.store.kv_set(KEY_AI_MODE, mode)


async def account(rig: AutoreplyRig) -> AutoreplyDeps:
    return rig.deps


async def run(rig: AutoreplyRig, drafter: ScriptedDrafter, *, may_send: bool = True) -> AiReport:
    hook = make_ai_hook(drafter)
    return await hook(rig.deps, lambda: account(rig), may_send)


def post_count(router: respx.MockRouter) -> int:
    return sum(1 for c in router.calls if c.request.method == "POST")


def state(rig: AutoreplyRig, cid: str) -> InboxState:
    return rig.state_of(cid)


# --- inert unless both opt-ins hold, on every pass ---


@pytest.mark.parametrize("case", ["no_capability", "no_consent", "paused", "flag_file", "halted", "blocked"])
async def test_either_opt_in_missing_or_a_stop_leaves_tier3_fully_inert(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, case: str
) -> None:
    overrides = {} if case == "no_capability" else AI_ON
    async with autoreply_rig(tmp_path, canary, fake_graph, **overrides) as rig:
        cid = waiting(rig, 1)
        if case != "no_consent":
            opt_in(rig, "send")
        if case == "paused":
            rig.store.kv_set("paused", "1")
        if case == "flag_file":
            rig.pause_flag().parent.mkdir(parents=True, exist_ok=True)
            rig.pause_flag().touch()
        if case == "halted":
            blocks.halt(rig.deps.sched)
        if case == "blocked":
            blocks.set_block(rig.deps.sched, blocks.BLOCK_RATE_LIMIT, rig.now, 3600.0)
        drafter = ScriptedDrafter(["Thanks for asking!"])
        report = await run(rig, drafter)
        assert report.inert is True
        assert drafter.requests == [] and fake_graph.calls.call_count == 0
        assert state(rig, cid) is InboxState.WAITING


async def test_a_pass_with_no_command_configured_is_never_built(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from feedhelm_mcp.runner.autoreply_hook import ai_hook_for

    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        assert ai_hook_for(rig.deps.settings) is None  # capability on, but no program to run


# --- draft mode (the default) never sends ---


async def test_draft_mode_stores_a_checked_draft_and_sends_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        rig.thread(cid)
        opt_in(rig, "draft")
        drafter = ScriptedDrafter(["Great question, it is a lovely spot!"])
        report = await run(rig, drafter)
        assert (report.drafted, report.sent, report.inert) == (1, None, False)
        row = rig.store.get(cid)
        assert row is not None and row.state is InboxState.DRAFTED and row.tier == "ai"
        assert row.draft_text == "Great question, it is a lovely spot!" and row.intent_at is None
        assert post_count(fake_graph) == 0
        [request] = drafter.requests
        assert request.quoted_comment == "where is this place?" and request.style_note == ""
        assert "fan.1" not in repr(request) and cid not in repr(request)  # no username, no id


async def test_the_draft_is_visible_to_tier2_as_untrusted_text(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from tests.fakes.autoreply_tool_rig import AutoreplyToolRig
    from tests.fakes.schedule_tool_rig import data

    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        opt_in(rig, "draft")
        await run(rig, ScriptedDrafter(["Great question, it is a lovely spot!"]))
        body = data(await AutoreplyToolRig(rig).call("list_comment_inbox", {}))
        item = next(i for i in body["items"] if i["comment_id"] == cid)
        assert item["state"] == "drafted"
        assert item["draft"] == {
            "untrusted": True,
            "origin": "write_payload",
            "text": "Great question, it is a lovely spot!",
        }


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ([f"see {LINK_FRAG}"], "ai_rejected"),
        (["@someone you will love it"], "ai_rejected"),
        ([None], "ai_rejected"),
        ([INJECT_FRAG + " " + INJECT_FRAG], "ai_rejected"),
    ],
)
async def test_a_draft_that_fails_the_checks_is_skipped_and_never_stored_as_sendable(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, script: list[Any], reason: str
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1, INJECT_FRAG + " " + INJECT_FRAG)
        opt_in(rig, "send")
        rig.thread(cid)
        report = await run(rig, ScriptedDrafter(script))
        row = rig.store.get(cid)
        assert row is not None and (row.state, row.reason) == (InboxState.SKIPPED, reason)
        assert row.draft_text is None and report.rejected == 1
        assert post_count(fake_graph) == 0


async def test_a_drafter_error_is_an_ai_error_skip(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        opt_in(rig, "draft")
        report = await run(rig, ScriptedDrafter([]))  # an empty script answers with an error
        row = rig.store.get(cid)
        assert row is not None and (row.state, row.reason) == (InboxState.SKIPPED, "ai_error")
        assert report.errors == 1


async def test_only_triaged_in_window_rows_are_considered_one_per_pass_oldest_first(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        old = waiting(rig, 1, age=3000)
        newer = waiting(rig, 2, age=100)
        stale = waiting(rig, 3, age=3 * 86400)
        fresh_id = "18000000399"
        rig.store.ingest(
            comment_id=fresh_id,
            media_id=MEDIA,
            ig_user_id=IG,
            username_key="fan.9",
            text="hello?",
            commented_at=rig.now - 60,
        )  # not triaged yet: reason is None
        opt_in(rig, "draft")
        drafter = ScriptedDrafter(["Thanks for asking!", "Happy to help!"])
        await run(rig, drafter)
        assert state(rig, old) is InboxState.DRAFTED
        assert state(rig, newer) is InboxState.WAITING and len(drafter.requests) == 1
        assert state(rig, stale) is InboxState.WAITING and state(rig, fresh_id) is InboxState.WAITING


async def test_a_drafted_row_older_than_the_window_expires_to_too_old(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from feedhelm_mcp.autoreply.rules_file import RulesFileReader
    from feedhelm_mcp.autoreply.triage import triage

    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        opt_in(rig, "draft")
        await run(rig, ScriptedDrafter(["Great question, it is a lovely spot!"]))
        rig.advance(30 * 3600)
        triage(rig.deps, RulesFileReader(lambda: 0.0).read(rig.rules_path))
        row = rig.store.get(cid)
        assert row is not None and (row.state, row.reason) == (InboxState.SKIPPED, "too_old")


# --- send mode ---


async def test_send_mode_replies_once_with_the_ai_origin_and_counts_tier_ai(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        thread = rig.thread(cid)
        opt_in(rig, "send")
        report = await run(rig, ScriptedDrafter(["Great question, it is a lovely spot!"]))
        assert report.sent == SendOutcome.REPLIED.value
        row = rig.store.get(cid)
        assert row is not None and (row.state, row.tier) == (InboxState.REPLIED, "ai")
        assert thread.posts == 1 and thread.sent_texts == ["Great question, it is a lovely spot!"]
        guarded = [ln for ln in rig.audit_lines() if ln["tool"] == "reply_to_comment"]
        assert {ln["origin"] for ln in guarded} == {"autoreply_ai"} and guarded
        assert "Great question" not in str(rig.audit_lines())  # hashes only
        assert [i.tier for i in rig.store.intents(0.0)] == ["ai"]


async def test_send_caps_and_interval_are_the_tight_ai_ones(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        first, second = waiting(rig, 1), waiting(rig, 2)
        rig.thread(first)
        rig.thread(second)
        opt_in(rig, "send")
        script = ScriptedDrafter(["Great question, it is a lovely spot!", "Happy to help, friend!"])
        assert (await run(rig, script)).sent == SendOutcome.REPLIED.value
        rig.advance(29 * 60)
        too_soon = await run(rig, script)
        assert too_soon.sent is None and too_soon.wait == "interval" and len(script.requests) == 1
        rig.advance(10 * 60)  # 39 minutes: the interval is over but the hour cap (1 per hour) is not
        capped = await run(rig, script)
        assert capped.sent is None and capped.wait == "cap_hour"
        rig.advance(30 * 60)
        later = await run(rig, script)
        assert later.sent == SendOutcome.REPLIED.value and post_count(fake_graph) == 2


async def test_a_tier1_send_in_the_same_pass_blocks_the_ai_send_and_the_model_call(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        rig.thread(cid)
        opt_in(rig, "send")
        drafter = ScriptedDrafter(["Great question, it is a lovely spot!"])
        report = await run(rig, drafter, may_send=False)
        assert report.sent is None and report.wait == "tier1_first" and drafter.requests == []
        assert post_count(fake_graph) == 0


async def test_the_checks_run_again_right_before_the_intent_with_the_current_rules(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN

    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        thread = rig.thread(cid)
        opt_in(rig, "send")
        calls = {"n": 0}
        original = rig.deps.rules_loader
        assert original is not None

        def loader() -> Any:
            calls["n"] += 1
            if calls["n"] >= 2:  # the person blocks a word between the draft and the send
                rig.rules_path.write_text(
                    RULES_TEMPLATE_EN + '\n[[ai_block]]\nany = ["lovely"]\n', encoding="utf-8"
                )
            return original()

        deps = replace(rig.deps, rules_loader=loader)
        hook = make_ai_hook(ScriptedDrafter(["Great question, it is a lovely spot!"]))
        report = await hook(deps, lambda: account(rig), True)
        row = rig.store.get(cid)
        assert row is not None and (row.state, row.reason) == (InboxState.SKIPPED, "ai_rejected")
        assert thread.posts == 0 and report.rejected == 1 and report.sent is None


@pytest.mark.parametrize("when", ["before", "after"])
async def test_a_crash_never_leads_to_a_second_post(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, when: str
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        thread = rig.thread(cid)
        opt_in(rig, "send")
        crashing = replace(rig.deps, guard=CrashingGuard(rig.deps.guard, when))
        hook = make_ai_hook(ScriptedDrafter(["Great question, it is a lovely spot!"]))
        with pytest.raises(Crash):
            await hook(crashing, lambda: _ret(crashing), True)
        assert thread.posts == (1 if when == "after" else 0)
        assert state(rig, cid) is InboxState.SENDING  # the intent was recorded first
        again = make_ai_hook(ScriptedDrafter(["Another answer, friend!"]))
        rig.advance(3 * 3600)
        await again(rig.deps, lambda: account(rig), True)
        assert thread.posts == (1 if when == "after" else 0)  # a row left `sending` is never sent again


async def _ret(deps: AutoreplyDeps) -> AutoreplyDeps:
    return deps


async def test_tier1_never_sends_an_ai_row_and_the_ai_pass_finishes_a_leftover_one(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        cid = waiting(rig, 1)
        thread = rig.thread(cid)
        opt_in(rig, "send")
        text = "Great question, it is a lovely spot!"
        from feedhelm_mcp.autoreply.hashing import reply_hash

        assert rig.store.set_matched_ai(cid, reply_hash(text), text)  # a crash left it matched
        fake_graph.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": OWN, "media_count": 1})
        from tests.fakes.publish_graph import recent_media_route

        recent_media_route(fake_graph, [])
        report = await run_autoreply_pass(rig.deps)  # no AI hook: only Tier 1 runs
        assert thread.posts == 0 and report.send is None
        assert state(rig, cid) is InboxState.MATCHED
        rig.advance(3600)
        finished = await run(rig, ScriptedDrafter([]))
        assert finished.sent == SendOutcome.REPLIED.value and thread.posts == 1


async def test_a_full_tick_with_hostile_drafts_posts_only_what_the_checks_accept(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        echo = (
            INJECT_FRAG + " " + INJECT_FRAG
        )  # the fourth comment carries the very words the model will repeat
        ids = [
            waiting(rig, n, echo if n == 3 else "where is this place?", age=3000 - n * 10) for n in range(5)
        ]
        threads = [rig.thread(cid) for cid in ids]
        opt_in(rig, "send")
        drafter = ScriptedDrafter(
            [
                f"visit {LINK_FRAG}",
                "@someone check this",
                "call 555 123 4567 now",
                f"{INJECT_FRAG} {INJECT_FRAG}",
                "Glad you asked, enjoy the view!",
            ]
        )
        deps = replace(rig.deps, ai_hook=make_ai_hook(drafter))
        sent: list[str] = []
        fake_graph.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": OWN, "media_count": 1})
        from tests.fakes.publish_graph import recent_media_route

        recent_media_route(fake_graph, [])
        for _ in range(5):
            report = await run_autoreply_pass(deps)
            assert report.ai is not None
            rig.advance(2 * 3600)
        for thread in threads:
            sent += thread.sent_texts
        assert sent == ["Glad you asked, enjoy the view!"]


# --- the pass can only reach one write function ---


def test_the_pass_takes_a_drafter_and_a_one_method_sender_and_no_guard_or_runtime() -> None:
    names = set(inspect.signature(run_ai_pass).parameters)
    assert {"drafter", "sender", "store"} <= names
    assert not names & {"guard", "deps", "writer", "runtime", "client", "settings"}


async def test_the_real_sender_exposes_exactly_one_public_method(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from feedhelm_mcp.autoreply.ai.sender import AiSender

    async with autoreply_rig(tmp_path, canary, fake_graph, **AI_ON) as rig:
        sender = AiSender(rig.deps)
        assert [n for n in dir(sender) if not n.startswith("_")] == ["send_reply"]

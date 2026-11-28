"""Triage: text screens strictly before rules; matched rows carry their rendered reply and hash (AUTO-03)."""

import itertools
from pathlib import Path
from typing import Any

import respx

from feedhelm_mcp.autoreply.guard_port import reply_hash
from feedhelm_mcp.autoreply.model import InboxRow, InboxState, SkipReason
from feedhelm_mcp.autoreply.rules import load_rules
from feedhelm_mcp.autoreply.rules_file import RulesFileResult
from feedhelm_mcp.autoreply.triage import KEY_LAST_VARIANT, TriageReport, triage
from tests.fakes.autoreply_rig import AutoreplyRig, autoreply_rig
from tests.fakes.hostile import FRAGMENTS, INJECT_FRAG


def fast() -> float:
    fast.t += 0.0001  # type: ignore[attr-defined]
    return fast.t  # type: ignore[attr-defined]


fast.t = 0.0  # type: ignore[attr-defined]

DATA: dict[str, Any] = {
    "version": 1,
    "skip": [{"id": "sensitive", "any": ["refund", "lawyer"]}],
    "rule": [
        {
            "id": "thanks",
            "any": ["thanks", "thank you", "love it"],
            "replies": ["Thank you, {username}!", "Thanks so much, {username}!"],
        },
        {"id": "price", "regex": r"\b(?:how much|price)\b", "replies": ["Details are in the post."]},
    ],
}


def result(data: dict[str, Any] | None = None, sha: str = "aaaaaaaaaaaa") -> RulesFileResult:
    loaded = load_rules(data or DATA, fast)
    assert loaded.rules is not None
    return RulesFileResult("ok", loaded.rules, (), sha)


def invalid(sha: str | None = "bbbbbbbbbbbb") -> RulesFileResult:
    return RulesFileResult("invalid", None, (), sha)


def add(
    rig: AutoreplyRig,
    comment_id: str,
    text: str | None,
    *,
    username: str | None = "fan_one",
    age: float = 300,
) -> None:
    rig.store.ingest(
        comment_id=comment_id,
        media_id="17920000001",
        ig_user_id=rig.deps.ig_user_id,
        username_key=username,
        text=text,
        commented_at=rig.now - age,
    )


def row(rig: AutoreplyRig, comment_id: str) -> InboxRow:
    found = rig.store.get(comment_id)
    assert found is not None
    return found


async def run(rig: AutoreplyRig, rules: RulesFileResult) -> TriageReport:
    return triage(rig.deps, rules)


async def test_a_keyword_match_becomes_matched_with_its_rendered_reply_and_hash(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000101", "Thanks, love it!")
        report = await run(rig, result())
        matched = row(rig, "18000000101")
        assert matched.state is InboxState.MATCHED and matched.rule_id == "thanks"
        assert matched.draft_text in {"Thank you, fan_one!", "Thanks so much, fan_one!"}
        assert matched.reply_hash == reply_hash(matched.draft_text or "")
        assert report.matched == 1


async def test_screens_run_before_rules_so_a_link_or_mention_never_matches(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000102", "thanks, see https://evil.example")
        add(rig, "18000000103", "thanks " + chr(0xFF20) + "friend")
        add(rig, "18000000104", "thanks visit evil.example today")
        await run(rig, result())
        assert (row(rig, "18000000102").state, row(rig, "18000000102").reason) == (
            InboxState.SKIPPED,
            SkipReason.HAS_LINK.value,
        )
        assert row(rig, "18000000103").reason == SkipReason.HAS_MENTION.value
        assert row(rig, "18000000104").reason == SkipReason.HAS_LINK.value


async def test_a_skip_rule_wins_over_a_matching_rule(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000105", "thanks but I want a refund")
        await run(rig, result())
        skipped = row(rig, "18000000105")
        assert (skipped.state, skipped.reason, skipped.rule_id) == (
            InboxState.SKIPPED,
            SkipReason.SKIP_RULE.value,
            "sensitive",
        )


async def test_no_match_and_emoji_only_stay_waiting_and_are_not_evaluated_again(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000106", "what a lovely colour")
        add(rig, "18000000107", "\U0001f60d\U0001f60d")
        first = await run(rig, result())
        assert first.waiting == 2
        assert row(rig, "18000000106").state is InboxState.WAITING
        assert row(rig, "18000000107").state is InboxState.WAITING
        again = await run(rig, result())  # same rules version: nothing to look at
        assert again.waiting == 0 and again.matched == 0


async def test_a_new_rules_version_looks_at_waiting_rows_again(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000108", "what a lovely colour")
        await run(rig, result())
        assert row(rig, "18000000108").state is InboxState.WAITING
        more = {
            **DATA,
            "rule": [*DATA["rule"], {"id": "colour", "any": ["colour"], "replies": ["Glad you like it."]}],
        }
        await run(rig, result(more, sha="cccccccccccc"))
        assert row(rig, "18000000108").state is InboxState.MATCHED
        assert row(rig, "18000000108").rule_id == "colour"


async def test_a_template_that_needs_a_username_is_skipped_when_the_name_is_not_plain(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000109", "thanks", username=None)
        add(rig, "18000000110", "how much is it", username=None)  # template without a placeholder
        await run(rig, result())
        assert row(rig, "18000000109").reason == SkipReason.BAD_USERNAME.value
        assert row(rig, "18000000110").state is InboxState.MATCHED
        assert row(rig, "18000000110").draft_text == "Details are in the post."


async def test_an_invalid_rules_file_matches_nothing_and_notes_each_version_once(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000111", "thanks")
        first = await run(rig, invalid())
        await run(rig, invalid())
        assert first.rules_invalid and first.matched == 0
        assert row(rig, "18000000111").state is InboxState.WAITING
        lines = [ln for ln in rig.audit_lines() if ln["payload"].get("reason") == "rules_invalid"]
        assert len(lines) == 1
        await run(rig, invalid("dddddddddddd"))
        lines = [ln for ln in rig.audit_lines() if ln["payload"].get("reason") == "rules_invalid"]
        assert len(lines) == 2
        await run(rig, result(sha="eeeeeeeeeeee"))  # fixed file: the waiting row is now answerable
        assert row(rig, "18000000111").state is InboxState.MATCHED


async def test_a_missing_rules_file_matches_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000112", "thanks")
        report = await run(rig, RulesFileResult("missing", None, (), None))
        assert report.rules_invalid and row(rig, "18000000112").state is InboxState.WAITING


async def test_rows_past_the_age_window_expire_to_too_old(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000113", "thanks", age=25 * 3600)
        add(rig, "18000000114", "thanks", age=60)
        rig.store.ingest(
            comment_id="18000000115",
            media_id="17920000001",
            ig_user_id=rig.deps.ig_user_id,
            username_key="fan_two",
            text="thanks",
            commented_at=rig.now - 30 * 3600,
        )
        rig.store.set_matched("18000000115", "thanks", reply_hash("x"))
        report = await run(rig, result())
        assert row(rig, "18000000113").reason == SkipReason.TOO_OLD.value
        assert row(rig, "18000000115").reason == SkipReason.TOO_OLD.value
        assert row(rig, "18000000114").state is InboxState.MATCHED
        assert report.expired == 2


async def test_consecutive_matches_of_one_rule_do_not_repeat_the_variant(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        for i in range(8):
            add(rig, f"1800000020{i}", "thanks", username=f"user_{i}", age=600 - i)
        await run(rig, result())
        drafts = [(row(rig, f"1800000020{i}").draft_text or "").split(",")[0] for i in range(8)]
        stems = [d.removesuffix("!").split(" ")[0] for d in drafts]
        assert all(a != b for a, b in itertools.pairwise(stems))
        assert rig.store.kv_get(KEY_LAST_VARIANT) in {"0", "1"}


async def test_a_purged_text_stays_waiting(tmp_path: Path, canary: str, fake_graph: respx.MockRouter) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000116", "thanks")
        rig.store._db.execute("UPDATE comment_inbox SET text=NULL")
        report = await run(rig, result())
        assert report.matched == 0 and row(rig, "18000000116").state is InboxState.WAITING


async def test_audit_lines_name_the_decision_without_text(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000117", INJECT_FRAG + " thanks")
        add(rig, "18000000118", "thanks")
        add(rig, "18000000119", "refund please")
        await run(rig, result())
        raw = (rig.state_dir / "audit-log.jsonl").read_text()
        assert not any(fragment in raw for fragment in FRAGMENTS) and "fan_one" not in raw
        tools = {ln["tool"] for ln in rig.audit_lines()}
        assert {"autoreply.match", "autoreply.skip"} <= tools
        match_line = next(ln for ln in rig.audit_lines() if ln["tool"] == "autoreply.match")
        assert (
            match_line["payload"]["rule_id"] == "thanks"
            and match_line["payload"]["rules_sha"] == "aaaaaaaaaaaa"
        )

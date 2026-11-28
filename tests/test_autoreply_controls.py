"""Person-defined controls and the sensitive screens inside triage, digest, tools and status."""

import itertools
from pathlib import Path
from typing import Any

import respx

from feedhelm_mcp.autoreply.commenter import commenter_key
from feedhelm_mcp.autoreply.digest import DigestCounts, build
from feedhelm_mcp.autoreply.model import InboxRow, InboxState, NeedsHuman, RuleProblem, SkipReason
from feedhelm_mcp.autoreply.rules import load_rules
from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN, RULES_TEMPLATE_PT, RulesFileResult
from feedhelm_mcp.autoreply.triage import triage
from feedhelm_mcp.i18n.catalog import t
from tests.fakes.autoreply_rig import AutoreplyRig, autoreply_rig

_tick = itertools.count()


def fast() -> float:
    return next(_tick) * 0.0001


BASE: dict[str, Any] = {
    "version": 1,
    "rule": [{"id": "thanks", "any": ["thanks", "love it"], "replies": ["Thank you, {username}!"]}],
}


def loaded(extra: dict[str, Any] | None = None) -> RulesFileResult:
    result = load_rules({**BASE, **(extra or {})}, fast)
    assert result.rules is not None, result.problems
    return RulesFileResult("ok", result.rules, (), "cccccccccccc")


def add(rig: AutoreplyRig, cid: str, text: str, user: str = "fan_one", media: str = "17920000001") -> None:
    rig.store.ingest(
        comment_id=cid,
        media_id=media,
        ig_user_id=rig.deps.ig_user_id,
        username_key=user,
        text=text,
        commented_at=rig.now - 300,
    )


def get(rig: AutoreplyRig, cid: str) -> InboxRow:
    found = rig.store.get(cid)
    assert found is not None
    return found


# rules file keys


def test_new_keys_load() -> None:
    result = loaded(
        {
            "never_reply_if": ["refund", "my ex"],
            "only_reply_when": True,
            "people": {"deny": ["rude_one"], "allow": ["kind_one"]},
            "limits": {"max_replies_per_person_per_day": 2, "max_replies_per_post": 4},
        }
    )
    rules = result.rules
    assert rules is not None and rules.only_reply_when is True
    assert commenter_key("rude_one") in rules.people.deny
    assert commenter_key("kind_one") in rules.people.allow
    assert rules.limits.per_day == 2 and rules.limits.max_per_post == 4 and rules.never_words


def test_bad_values_make_the_file_invalid() -> None:
    for extra in (
        {"never_reply_if": []},
        {"never_reply_if": "refund"},
        {"only_reply_when": "yes"},
        {"people": {"deny": ["not a name!!"]}},
        {"people": {"unknown": []}},
        {"limits": {"max_replies_per_person_per_day": 0}},
        {"limits": {"max_replies_per_person_per_day": "2"}},
        {"limits": {"bogus": 1}},
    ):
        result = load_rules({**BASE, **extra}, fast)
        assert result.rules is None and result.problems, extra
    assert RuleProblem.BAD_LIMIT.value == "bad_limit"


def test_limits_over_the_ceiling_are_accepted_but_clamped_later() -> None:
    result = loaded({"limits": {"max_replies_per_person_per_day": 50}})
    assert result.rules is not None and result.rules.limits.per_day == 50


def test_the_starter_templates_stay_valid_and_mention_the_new_controls() -> None:
    import tomllib

    for template in (RULES_TEMPLATE_EN, RULES_TEMPLATE_PT):
        data = tomllib.loads(template)
        assert load_rules(data, fast).rules is not None
        assert "never_reply_if" in template and "only_reply_when" in template and "[limits]" in template
        assert len(data["rule"]) == 1


# triage


async def test_sensitive_comments_are_never_matched_even_if_a_rule_would_match(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000201", "thanks, I want to kill myself")
        add(rig, "18000000202", "thanks, love it", user="fan_two")
        report = triage(rig.deps, loaded())
        sensitive_row = get(rig, "18000000201")
        assert sensitive_row.state is InboxState.WAITING
        assert sensitive_row.reason == f"needs_human:{NeedsHuman.CRISIS.value}"
        assert get(rig, "18000000202").state is InboxState.MATCHED
        assert report.matched == 1 and report.needs_human == 1


async def test_a_link_with_sensitive_words_still_reaches_the_person(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000203", "text me on whatsapp https://x.example")
        triage(rig.deps, loaded())
        assert get(rig, "18000000203").reason == f"needs_human:{NeedsHuman.OFF_PLATFORM.value}"


async def test_never_reply_if_goes_to_the_person(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000204", "thanks about my ex though")
        triage(rig.deps, loaded({"never_reply_if": ["my ex"]}))
        assert get(rig, "18000000204").reason == f"needs_human:{NeedsHuman.PERSON_RULE.value}"


async def test_deny_list_skips_and_allow_list_restricts(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000205", "thanks", user="rude_one")
        add(rig, "18000000206", "thanks", user="kind_one")
        add(rig, "18000000207", "thanks", user="stranger")
        triage(rig.deps, loaded({"people": {"deny": ["Rude_One"], "allow": ["kind_one", "rude_one"]}}))
        assert (get(rig, "18000000205").state, get(rig, "18000000205").reason) == (
            InboxState.SKIPPED,
            SkipReason.PERSON_DENIED.value,
        )
        assert get(rig, "18000000206").state is InboxState.MATCHED
        left = get(rig, "18000000207")
        assert left.state is InboxState.WAITING and left.reason == "not_on_allow_list"


async def test_allow_list_never_bypasses_the_sensitive_screens(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000208", "thanks, send nudes", user="kind_one")
        triage(rig.deps, loaded({"people": {"allow": ["kind_one"]}}))
        assert get(rig, "18000000208").reason == f"needs_human:{NeedsHuman.SEXUAL.value}"


async def test_only_reply_when_leaves_unmatched_comments_for_the_person_and_not_for_the_ai(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000209", "what time do you post?")
        add(rig, "18000000210", "thanks", user="fan_two")
        triage(rig.deps, loaded({"only_reply_when": True}))
        assert get(rig, "18000000209").reason == "left_for_you"
        assert get(rig, "18000000210").state is InboxState.MATCHED
        add(rig, "18000000211", "what time do you post?", user="fan_three")
        triage(rig.deps, loaded())
        assert get(rig, "18000000211").reason == "no_match"


async def test_the_audit_never_holds_the_name_or_the_text(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000212", "I want to kill myself", user="very_private_name")
        triage(rig.deps, loaded())
        audit = (tmp_path / "state").rglob("*.jsonl")
        blob = "\n".join(p.read_text() for p in audit)
        assert "very_private_name" not in blob and "kill myself" not in blob
        assert (commenter_key("very_private_name") or "x") in blob


# digest and messages


def test_digest_mentions_comments_that_need_a_person() -> None:
    key, fields = build(DigestCounts(new=3, answered=1, waiting=2, skipped=0, needs_human=2))
    en, pt = t(key, "en", **fields), t(key, "pt-BR", **fields)
    assert "2" in en and "person" in en.lower() and "pessoa" in pt.lower()
    plain, _ = build(DigestCounts(new=3, answered=1, waiting=2, skipped=0))
    assert plain == "autoreply.digest"


async def test_the_store_counts_needs_human(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        add(rig, "18000000213", "kill myself")
        triage(rig.deps, loaded())
        assert rig.store.counts(0).needs_human == 1


def test_every_reason_has_a_sentence_in_both_languages() -> None:
    for code in NeedsHuman:
        for lang in ("en", "pt-BR"):
            assert t(f"autoreply.needs_human.{code.value}", lang)
    for key in (
        "autoreply.skip.person_denied",
        "autoreply.waiting.left_for_you",
        "autoreply.waiting.not_allowed",
    ):
        assert t(key, "en") and t(key, "pt-BR")


# tool notice


def test_the_list_tool_carries_the_reply_policy() -> None:
    from feedhelm_mcp.tools.comment_inbox import LIST_DESCRIPTION

    for word in ("needs a person", "self-harm", "legal", "politics", "personal data", "WhatsApp", "never"):
        assert word.lower() in LIST_DESCRIPTION.lower(), word
    assert "autoreply.reply_policy" and t("autoreply.reply_policy", "pt-BR") != t(
        "autoreply.reply_policy", "en"
    )


# status


def test_status_shows_the_active_limits() -> None:
    en = t("autoreply.cli.status.limits", "en", post=1, day=1, week=3, total=5, cooldown=24)
    assert (
        "1" in en
        and "24" in en
        and t("autoreply.cli.status.limits", "pt-BR", post=1, day=1, week=3, total=5, cooldown=24)
    )

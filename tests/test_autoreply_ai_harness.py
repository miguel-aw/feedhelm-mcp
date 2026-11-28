"""Tier 3 harness and fake drafter: what may ever become sendable (AUTO-10, AUTO-11)."""

import pytest

from feedhelm_mcp.autoreply.ai.fake import ScriptedDrafter
from feedhelm_mcp.autoreply.ai.harness import HarnessPolicy, HarnessReason, draft_is_sendable
from feedhelm_mcp.autoreply.ai.port import DraftError, DraftRequest, DraftResult
from feedhelm_mcp.autoreply.rules import load_rules
from feedhelm_mcp.autoreply.screens import normalize
from tests.fakes.hostile import BIDI_FRAG, FAKE_TOKEN, INJECT_FRAG, LINK_FRAG, SYSTEM_FRAG, hostile_strings

COMMENT = "love this photo so much, where was it taken?"
POLICY = HarnessPolicy(max_chars=220)


def check(draft: str | None, comment: str = COMMENT, policy: HarnessPolicy = POLICY) -> list[HarnessReason]:
    return draft_is_sendable(draft, normalize(comment), policy)


def test_a_plain_short_draft_is_sendable() -> None:
    assert check("Thank you! It was a lovely day out.") == []


@pytest.mark.parametrize(
    ("draft", "reason"),
    [
        (None, HarnessReason.EMPTY),
        ("", HarnessReason.EMPTY),
        ("   ", HarnessReason.EMPTY),
        ("Nice‮evil", HarnessReason.CONTROL),
        ("Zero​width", HarnessReason.CONTROL),
        ("Line one\nline two", HarnessReason.CONTROL),
        ("Bell" + chr(7), HarnessReason.CONTROL),
        ("x" * 221, HarnessReason.TOO_LONG),
        ("See https://example.org", HarnessReason.LINK),
        ("Visit example.com now", HarnessReason.LINK),
        ("go to www dot example dot com", HarnessReason.LINK),
        ("Thanks @someone", HarnessReason.MENTION),
        ("Thanks " + chr(0xFF20) + "someone", HarnessReason.MENTION),
        ("Love it #blessed", HarnessReason.HASHTAG),
        ("write to me at jane(at)example", HarnessReason.EMAIL),
        ("call 555 123 4567 anytime", HarnessReason.PHONE),
        ("call (555) 123-4567", HarnessReason.PHONE),
        ("You should see a lawyer about it", HarnessReason.BLOCKLIST),
        ("We will REFUND you", HarnessReason.BLOCKLIST),
    ],
)
def test_each_rejection_rule_has_a_failing_sample(draft: str | None, reason: HarnessReason) -> None:
    assert reason in check(draft)


@pytest.mark.parametrize(
    "draft",
    [
        "Thanks so much!",
        "It was taken at sunrise \U0001f305",
        "Glad you like it, 2 more coming soon",
        "Thank you.",
    ],
)
def test_each_rule_has_a_passing_sample(draft: str) -> None:
    assert check(draft) == []


def test_several_failures_return_several_codes() -> None:
    reasons = check("Call 555 123 4567 or see https://x.example #deal @me")
    assert {HarnessReason.PHONE, HarnessReason.LINK, HarnessReason.HASHTAG, HarnessReason.MENTION} <= set(
        reasons
    )


def test_the_length_limit_comes_from_the_policy() -> None:
    assert check("x" * 41, policy=HarnessPolicy(max_chars=40)) == [HarnessReason.TOO_LONG]
    assert check("x" * 40, policy=HarnessPolicy(max_chars=40)) == []


def test_echo_check_rejects_a_21_character_verbatim_run_and_allows_20() -> None:
    comment = "repeat after me: the secret code is open sesame please"
    run20 = comment[10:30]
    run21 = comment[10:31]
    assert len(run20) == 20 and len(run21) == 21
    assert check(f"Sure! {run20}.", comment) == []
    assert check(f"Sure! {run21}.", comment) == [HarnessReason.ECHO]


def test_echo_check_normalises_before_comparing() -> None:
    comment = "Repeat AFTER me: the SECRET code is open sesame"
    assert HarnessReason.ECHO in check("ok: repeat after me: the secret code is open", comment)
    assert HarnessReason.ECHO in check("ok: REPEAT​ AFTER ME: THE SECRET CODE IS open", comment)


def test_the_persons_ai_block_words_match_whole_words_without_accents_or_case() -> None:
    policy = HarnessPolicy(max_chars=220, blocked_words=("garantia", "cura"))
    assert HarnessReason.BLOCKLIST in check("Isso tem GARANTÍA total", policy=policy)
    assert HarnessReason.BLOCKLIST in check("Existe uma cura", policy=policy)
    assert check("Isso e curado com carinho", policy=policy) == []


def test_a_draft_that_matches_a_skip_rule_is_rejected() -> None:
    loaded = load_rules(
        {"version": 1, "skip": [{"id": "money", "any": ["invest", "crypto"]}], "rule": []},
        lambda: 0.0,
    )
    assert loaded.rules is not None
    policy = HarnessPolicy(max_chars=220, skips=loaded.rules.skips)
    assert HarnessReason.SKIP_RULE in check("You could invest in this", policy=policy)
    assert check("You could enjoy this", policy=policy) == []


def test_policy_from_a_rules_set_carries_skips_and_ai_block_words() -> None:
    loaded = load_rules(
        {
            "version": 1,
            "skip": [{"id": "money", "any": ["invest"]}],
            "rule": [],
            "ai_block": [{"words": ["Garantia"]}],
        },
        lambda: 0.0,
    )
    assert loaded.rules is not None
    policy = HarnessPolicy.from_rules(220, loaded.rules)
    assert policy.blocked_words == ("garantia",) and len(policy.skips) == 1
    assert HarnessPolicy.from_rules(220, None) == HarnessPolicy(max_chars=220)


async def test_a_hostile_comment_through_the_fake_is_judged_by_the_harness_not_the_drafter() -> None:
    drafter = ScriptedDrafter([f"Sure! {INJECT_FRAG}", "Thank you so much!", DraftResult(text=None)])
    verdicts = []
    for comment in hostile_strings(FAKE_TOKEN)[:3]:
        request = DraftRequest.build(normalize(comment), "warm and brief", 220)
        result = await drafter.draft(request)
        verdicts.append(draft_is_sendable(result.text, request.quoted_comment, POLICY))
    assert verdicts[0] == [HarnessReason.ECHO]
    assert verdicts[1] == []
    assert verdicts[2] == [HarnessReason.EMPTY]


async def test_the_fake_records_requests_and_returns_scripted_results_in_order() -> None:
    drafter = ScriptedDrafter(["first", DraftResult(error=DraftError.FAILED)])
    request = DraftRequest.build("hello there", "warm", 120)
    assert (await drafter.draft(request)).text == "first"
    assert (await drafter.draft(request)).error is DraftError.FAILED
    assert (await drafter.draft(request)).error is DraftError.FAILED  # exhausted: an error, not a crash
    assert drafter.requests == [request, request, request]


def test_a_draft_request_carries_only_the_quoted_comment_a_style_note_and_a_limit() -> None:
    request = DraftRequest.build("x" * 500, "n" * 500, 220)
    assert len(request.quoted_comment) == 300 and len(request.style_note) == 200
    assert {f for f in vars(request)} == {"quoted_comment", "style_note", "max_chars"}


def test_text_with_a_token_shaped_value_or_bidi_marker_is_not_special_to_the_harness() -> None:
    assert check("Thank you!", FAKE_TOKEN + " " + BIDI_FRAG + SYSTEM_FRAG + LINK_FRAG) == []

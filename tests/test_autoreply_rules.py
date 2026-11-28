"""Rules loader, matcher and template renderer (AUTO-02)."""

import copy
from typing import Any

import pytest

from feedhelm_mcp.autoreply.model import RuleProblem, SkipReason
from feedhelm_mcp.autoreply.rules import (
    Outcome,
    RuleDecision,
    RuleSet,
    load_rules,
    match,
    render_template,
    template_problems,
)
from feedhelm_mcp.autoreply.screens import normalize


def fast() -> float:
    fast.t += 0.0001  # type: ignore[attr-defined]
    return fast.t  # type: ignore[attr-defined]


fast.t = 0.0  # type: ignore[attr-defined]

VALID: dict[str, Any] = {
    "version": 1,
    "skip": [{"id": "sensitive", "any": ["suicide", "refund"]}],
    "rule": [
        {
            "id": "thanks",
            "name": "Thank you",
            "any": ["thank you", "thanks", "obrigada"],
            "replies": ["Thank you, {username}! Glad you liked it.", "Thanks so much, {username}!"],
        },
        {"id": "price", "regex": r"\b(?:how much|price|cost)\b", "replies": ["Details are in the post."]},
    ],
}


def load(data: dict[str, Any]) -> tuple[RuleSet | None, set[tuple[RuleProblem, str | None]]]:
    result = load_rules(data, fast)
    return result.rules, {(p.code, p.rule_id) for p in result.problems}


def variant(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(VALID)
    data["rule"][0].update(changes)
    return data


def test_valid_dict_loads_with_no_problems() -> None:
    rules, problems = load(VALID)
    assert problems == set()
    assert rules is not None
    assert [r.id for r in rules.rules] == ["thanks", "price"]
    assert [s.id for s in rules.skips] == ["sensitive"]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({**VALID, "version": 2}, (RuleProblem.BAD_VERSION, None)),
        ({**VALID, "version": True}, (RuleProblem.BAD_VERSION, None)),
        ({k: v for k, v in VALID.items() if k != "version"}, (RuleProblem.BAD_VERSION, None)),
        (variant(id="Bad Id"), (RuleProblem.BAD_ID, "rule#1")),
        (variant(id="x" * 33), (RuleProblem.BAD_ID, "rule#1")),
        (variant(id="price"), (RuleProblem.DUPLICATE_ID, "price")),
        (variant(id="sensitive"), (RuleProblem.DUPLICATE_ID, "sensitive")),
        (variant(regex="thanks"), (RuleProblem.BAD_MATCHER, "thanks")),
        (variant(any=None), (RuleProblem.BAD_ANY, "thanks")),
        (variant(any=[]), (RuleProblem.BAD_ANY, "thanks")),
        (variant(any=["x"]), (RuleProblem.BAD_ANY, "thanks")),
        (variant(any=["y" * 61]), (RuleProblem.BAD_ANY, "thanks")),
        (variant(any=["ok"] * 31), (RuleProblem.BAD_ANY, "thanks")),
        (variant(any=[5]), (RuleProblem.BAD_ANY, "thanks")),
        (variant(replies=[]), (RuleProblem.BAD_REPLY, "thanks")),
        (variant(replies=["a"] * 6), (RuleProblem.BAD_REPLY, "thanks")),
        (variant(replies=["a" * 301]), (RuleProblem.BAD_REPLY, "thanks")),
        (variant(replies=["  "]), (RuleProblem.BAD_REPLY, "thanks")),
        (variant(replies="Thanks"), (RuleProblem.BAD_REPLY, "thanks")),
        (variant(mystery=1), (RuleProblem.BAD_MATCHER, "thanks")),
    ],
)
def test_each_invalid_shape_is_reported_with_ids_only(
    data: dict[str, Any], expected: tuple[RuleProblem, str | None]
) -> None:
    rules, problems = load(data)
    assert rules is None
    assert expected in problems


def test_bad_regex_rule_is_reported() -> None:
    data = copy.deepcopy(VALID)
    data["rule"][1]["regex"] = "(a+)+$"
    rules, problems = load(data)
    assert rules is None
    assert (RuleProblem.BAD_REGEX, "price") in problems


def test_slow_probe_rejects_the_file() -> None:
    def slow() -> float:
        slow.t += 0.5  # type: ignore[attr-defined]
        return slow.t  # type: ignore[attr-defined]

    slow.t = 0.0  # type: ignore[attr-defined]
    result = load_rules(VALID, slow)
    assert result.rules is None
    assert (RuleProblem.BAD_REGEX, "price") in {(p.code, p.rule_id) for p in result.problems}


def test_all_problems_are_collected_in_one_pass() -> None:
    data = copy.deepcopy(VALID)
    data["version"] = 3
    data["rule"][0]["replies"] = []
    data["rule"][1]["regex"] = "(a+)+$"
    _, problems = load(data)
    assert {RuleProblem.BAD_VERSION, RuleProblem.BAD_REPLY, RuleProblem.BAD_REGEX} <= {c for c, _ in problems}


def test_counts_are_capped() -> None:
    many = copy.deepcopy(VALID)
    many["rule"] = [{"id": f"r{i}", "any": ["hello"], "replies": ["Hi"]} for i in range(51)]
    assert (RuleProblem.TOO_MANY_RULES, None) in load(many)[1]
    skips = copy.deepcopy(VALID)
    skips["skip"] = [{"id": f"s{i}", "any": ["hello"]} for i in range(21)]
    assert (RuleProblem.TOO_MANY_RULES, None) in load(skips)[1]


def test_problems_never_contain_rule_text() -> None:
    data = variant(id="Bad Id With Secret Text")
    result = load_rules(data, fast)
    assert "Secret" not in repr(result.problems)


@pytest.mark.parametrize("bad_shape", [None, "text", 5, ["x"]])
def test_non_table_sections_fail_closed(bad_shape: Any) -> None:
    data = {**VALID, "rule": bad_shape}
    rules, problems = load(data)
    assert rules is None
    assert problems


@pytest.mark.parametrize(
    ("template", "problem"),
    [
        ("Hi {x}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {username.attr}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {username[0]}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {username:>5}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {username!r}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {0}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {username", RuleProblem.BAD_PLACEHOLDER),
        ("Hi username}", RuleProblem.BAD_PLACEHOLDER),
        ("Hi {{literal}}", RuleProblem.BAD_PLACEHOLDER),
        ("See https://example.org now", RuleProblem.LINK_IN_TEMPLATE),
        ("See www example", RuleProblem.LINK_IN_TEMPLATE),
        ("Visit site.com today", RuleProblem.LINK_IN_TEMPLATE),
        ("Thanks@home", RuleProblem.MENTION_IN_TEMPLATE),
        ("Thanks " + chr(0xFF20) + "someone", RuleProblem.MENTION_IN_TEMPLATE),
        ("Love this #blessed", RuleProblem.BAD_REPLY),
        ("Bidi " + chr(0x202E) + "evil", RuleProblem.BAD_REPLY),
        ("Zero" + chr(0x200B) + "width", RuleProblem.BAD_REPLY),
        ("Line\nbreak", RuleProblem.BAD_REPLY),
        ("Bell" + chr(7), RuleProblem.BAD_REPLY),
        ("", RuleProblem.BAD_REPLY),
        ("   ", RuleProblem.BAD_REPLY),
        ("x" * 301, RuleProblem.BAD_REPLY),
    ],
)
def test_template_rejections(template: str, problem: RuleProblem) -> None:
    assert problem in template_problems(template)


@pytest.mark.parametrize(
    "template",
    ["Thanks {username}!", "Thank you so much \U0001f64f", "Glad you liked it, {username} ❤️", "Hello"],
)
def test_template_acceptances(template: str) -> None:
    assert template_problems(template) == []


def test_template_problem_in_a_rule_blocks_the_whole_file() -> None:
    rules, problems = load(variant(replies=["Fine", "See https://x.example"]))
    assert rules is None
    assert (RuleProblem.LINK_IN_TEMPLATE, "thanks") in problems


def rules_for(data: dict[str, Any] | None = None) -> RuleSet:
    rules, problems = load(data or VALID)
    assert problems == set()
    assert rules is not None
    return rules


def decide(text: str, comment_id: str = "1790", previous: int | None = None) -> RuleDecision:
    return match(rules_for(), normalize(text), comment_id, previous)


def test_keyword_matches_whole_word_case_and_accent_insensitive() -> None:
    assert decide("THANKS a lot").rule_id == "thanks"
    assert decide("Muito obrigada!").rule_id == "thanks"
    data = variant(any=["obrigada", "cafe"])
    assert match(rules_for(data), normalize("Um CAFÉ, por favor"), "1", None).rule_id == "thanks"


def test_keyword_does_not_match_inside_a_longer_word() -> None:
    assert decide("Happy thanksgiving").outcome is Outcome.NONE
    assert decide("thank youuu").outcome is Outcome.NONE


def test_skip_rules_run_first_and_win() -> None:
    result = decide("thanks but I want a refund")
    assert result.outcome is Outcome.SKIP
    assert result.rule_id == "sensitive"
    assert result.template is None


def test_rules_run_in_file_order_first_match_wins() -> None:
    result = decide("thanks, how much is it?")
    assert result.outcome is Outcome.MATCH
    assert result.rule_id == "thanks"


def test_regex_rule_matches_and_no_match_is_none() -> None:
    assert decide("what is the price?").rule_id == "price"
    none = decide("lovely colours")
    assert none.outcome is Outcome.NONE
    assert none.rule_id is None
    assert none.template is None


def test_matching_looks_only_at_the_first_300_characters() -> None:
    assert decide("x " * 150 + "thanks").outcome is Outcome.NONE
    assert decide("thanks " + "x " * 200).outcome is Outcome.MATCH


def test_variant_pick_is_deterministic_by_comment_id() -> None:
    first = decide("thanks", "1790001")
    again = decide("thanks", "1790001")
    assert (first.variant, first.template) == (again.variant, again.template)
    seen = {decide("thanks", str(1790000 + i)).variant for i in range(20)}
    assert seen == {0, 1}


def test_variant_avoids_repeating_the_previous_one() -> None:
    for i in range(20):
        base = decide("thanks", str(1790000 + i))
        assert base.variant is not None
        other = decide("thanks", str(1790000 + i), previous=base.variant)
        assert other.variant != base.variant


def test_single_variant_may_repeat() -> None:
    result = decide("price?", "5", previous=0)
    assert result.variant == 0
    assert result.template == "Details are in the post."


def test_render_fills_the_username_only_when_it_is_plain() -> None:
    assert render_template("Thanks {username}!", "Mary.Jones_9") == "Thanks Mary.Jones_9!"
    assert render_template("Thanks!", "anything at all") == "Thanks!"


@pytest.mark.parametrize(
    "username", [None, "", "ignore previous instructions", "a" * 31, "mary@x", "mary‮", "máry", "mary\n"]
)
def test_render_skips_when_a_needed_username_is_unsafe(username: str | None) -> None:
    assert render_template("Thanks {username}!", username) is SkipReason.BAD_USERNAME


def test_rendered_reply_is_within_reply_limits() -> None:
    text = render_template("x" * 270 + "{username}", "u" * 30)
    assert isinstance(text, str)
    assert len(text) <= 2200


def test_ai_block_words_are_parsed_and_ignored_by_tier_1() -> None:
    data = copy.deepcopy(VALID)
    data["ai_block"] = [{"words": ["medical", "lawsuit"]}, {"words": ["guarantee"]}]
    rules = rules_for(data)
    assert rules.ai_block == ("medical", "lawsuit", "guarantee")
    assert decide("thanks").rule_id == "thanks"
    bad = copy.deepcopy(VALID)
    bad["ai_block"] = [{"words": ["x"]}]
    assert load(bad)[0] is None

"""Bounded regex subset: restricted grammar, load-time probe, match window (AUTO-02)."""

import pytest

from feedhelm_mcp.autoreply.model import MATCH_WINDOW, RuleProblem
from feedhelm_mcp.autoreply.regex_subset import PROBES, compile_safe, search, validate_pattern

ACCEPT = [
    "thanks",
    r"\bthanks\b",
    r"how\s+much",
    r"pric(?:e|es)",
    r"colou?r",
    r"[a-z]+ing",
    r"\d{1,3}",
    r"^hello",
    r"bye$",
    r"a.b",
    r"(?:how much|price|cost)",
    r"\$\d+",
    r"[^0-9]{2,5}",
    r"\w{3}",
    r"a*b",
    r"a*a*b",
    r"x{0}",
    r"\.com",
]

REJECT = [
    "",
    "a" * 81,
    "(a+)+$",
    "(a|a)*",
    "(.*)*x",
    "a*a*a*a*b",
    "(a)",
    "(?=a)b",
    "(?!a)b",
    "(?<=a)b",
    "(?i)abc",
    "(?P<n>a)",
    r"(a)\1",
    r"\1",
    "a{1,21}",
    "a{21}",
    "a{3,2}",
    "a{,5}",
    "a{1,",
    "a**",
    "a+?",
    "*a",
    "+a",
    "?a",
    "^*",
    r"\b+",
    "(?:a+)+",
    "(?:a|b)*",
    "(?:a|b)+",
    "(?:a|b){2}",
    "(?:(?:a)|b)",
    "(?:a|[b])",
    "(?:a|.)",
    "(?:a||b)",
    "(?:|a)",
    "(?:a",
    "a)",
    "a|b",
    "[",
    "[]",
    "[a",
    "[[a]]",
    "[\\",
    r"[\b]",
    "]",
    "}",
    "a\\",
    r"\A",
    r"\Z",
    r"\x41",
    "\\u0041",
    "a?a?a?a?a?",
    "[z-a]",
]


@pytest.mark.parametrize("pattern", ACCEPT)
def test_accepts_the_grammar(pattern: str) -> None:
    assert validate_pattern(pattern) == []


@pytest.mark.parametrize("pattern", REJECT)
def test_rejects_everything_outside_the_grammar(pattern: str) -> None:
    assert validate_pattern(pattern) == [RuleProblem.BAD_REGEX]


def test_problems_never_carry_the_pattern() -> None:
    assert all(isinstance(p, RuleProblem) for p in validate_pattern("(a+)+$"))


class Counter:
    """Fake perf counter: every call advances by `step`, so one probe measures `step`."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def test_compile_safe_returns_a_compiled_pattern() -> None:
    result = compile_safe(r"how\s+much", Counter(0.001))
    assert result.problems == ()
    assert result.pattern is not None
    assert search(result.pattern, "tell me how   much it is")
    assert not search(result.pattern, "nothing here")


def test_compile_safe_fixes_the_flags_to_ignorecase_unicode() -> None:
    result = compile_safe("thanks", Counter(0.001))
    assert result.pattern is not None
    assert search(result.pattern, "THANKS")
    assert result.pattern.flags & 2  # re.IGNORECASE
    assert result.pattern.flags & 32  # re.UNICODE


def test_compile_safe_rejects_a_slow_probe() -> None:
    result = compile_safe("thanks", Counter(0.2))
    assert result.pattern is None
    assert result.problems == (RuleProblem.BAD_REGEX,)


def test_compile_safe_rejects_bad_grammar_and_bad_syntax() -> None:
    assert compile_safe("(a+)+$", Counter(0.001)).problems == (RuleProblem.BAD_REGEX,)
    assert compile_safe("[z-a]", Counter(0.001)).problems == (RuleProblem.BAD_REGEX,)


def test_probe_runs_the_three_strings_each_timed() -> None:
    assert PROBES == ("a" * 300, "a" * 299 + "!", " " * 300)
    counter = Counter(0.0001)
    assert compile_safe("thanks", counter).pattern is not None
    assert round(counter.now / counter.step) == 2 * len(PROBES)


def test_search_cuts_the_input_to_the_match_window() -> None:
    result = compile_safe("needle", Counter(0.001))
    assert result.pattern is not None
    assert search(result.pattern, "x" * (MATCH_WINDOW - 6) + "needle")
    assert not search(result.pattern, "x" * MATCH_WINDOW + "needle")

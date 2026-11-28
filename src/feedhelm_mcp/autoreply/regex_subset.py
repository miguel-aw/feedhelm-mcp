"""A bounded regex subset for person-written rules.

Python's `re` cannot be interrupted, so catastrophic shapes are removed up front: only
literals, single classes, anchors, `\\b \\d \\w \\s`, dot, non-capturing alternation of literals
(never quantified) and quantifiers directly after one atom are accepted. The input is also cut
to a short window and each pattern is timed on three probe strings at load.

Problems are codes only; the pattern text is never echoed.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.autoreply.model import (
    MATCH_WINDOW,
    MAX_PATTERN_LENGTH,
    MAX_QUANTIFIER_BOUND,
    MAX_UNBOUNDED_QUANTIFIERS,
    PROBE_BUDGET_SECONDS,
    RuleProblem,
)

type Probe = Callable[[], float]

# Total quantifiers allowed in one pattern (bounded ones multiply, so keep the product small).
MAX_QUANTIFIERS: Final = 4
PROBES: Final = ("a" * 300, "a" * 299 + "!", " " * 300)
FLAGS: Final = re.IGNORECASE | re.UNICODE

_SPECIAL: Final = frozenset("\\.[](){}*+?|^$")
_SHORTHAND: Final = "dws"
_DIGITS: Final = "0123456789"


@dataclass(frozen=True)
class CompileResult:
    pattern: "re.Pattern[str] | None"
    problems: tuple[RuleProblem, ...] = ()


def _parse_bounds(body: str) -> tuple[int, int | None] | None:
    """`m`, `m,n` or `m,` with ASCII digits only; None when malformed or out of bounds."""
    low_text, comma, high_text = body.partition(",")
    if not low_text or any(c not in _DIGITS for c in low_text) or any(c not in _DIGITS for c in high_text):
        return None
    low = int(low_text)
    if low > MAX_QUANTIFIER_BOUND:
        return None
    if not comma:
        return low, low
    if not high_text:
        return low, None
    high = int(high_text)
    if high > MAX_QUANTIFIER_BOUND or high < low:
        return None
    return low, high


def _escape_end(pattern: str, i: int, *, allow_shorthand: bool) -> int | None:
    """Index after a backslash escape at `i`, or None. Letters other than d w s are refused."""
    if i + 1 >= len(pattern):
        return None
    escaped = pattern[i + 1]
    if escaped in _SHORTHAND:
        return i + 2 if allow_shorthand else None
    return None if escaped.isalnum() else i + 2


def _class_end(pattern: str, i: int) -> int | None:
    """Index after a flat character class starting at `[`, or None."""
    j = i + 1
    if j < len(pattern) and pattern[j] == "^":
        j += 1
    items = 0
    while j < len(pattern):
        ch = pattern[j]
        if ch == "]":
            return j + 1 if items else None
        if ch == "[":
            return None
        if ch == "\\":
            end = _escape_end(pattern, j, allow_shorthand=True)
            if end is None:
                return None
            j = end
        else:
            j += 1
        items += 1
    return None


def _group_end(pattern: str, i: int) -> int | None:
    """Index after `(?:a|b|c)` made of literals only, or None."""
    if not pattern.startswith("(?:", i):
        return None
    j = i + 3
    chars = 0
    while j < len(pattern):
        ch = pattern[j]
        if ch == ")":
            return j + 1 if chars else None
        if ch == "|":
            if not chars:
                return None
            chars = 0
            j += 1
            if j < len(pattern) and pattern[j] == ")":
                return None
        elif ch == "\\":
            end = _escape_end(pattern, j, allow_shorthand=False)
            if end is None:
                return None
            j = end
            chars += 1
        elif ch in _SPECIAL:
            return None
        else:
            j += 1
            chars += 1
    return None


def _quantifier_end(pattern: str, i: int) -> tuple[int, bool] | None:
    """(next index, is_unbounded) for a quantifier at `i`, or None when malformed."""
    ch = pattern[i]
    if ch != "{":
        return i + 1, ch in "*+"
    end = pattern.find("}", i)
    if end == -1:
        return None
    bounds = _parse_bounds(pattern[i + 1 : end])
    if bounds is None:
        return None
    return end + 1, bounds[1] is None


def _structure_ok(pattern: str) -> bool:
    if not 0 < len(pattern) <= MAX_PATTERN_LENGTH:
        return False
    i = 0
    quantifiable = False
    unbounded = 0
    quantifiers = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch in "*+?{":
            parsed = _quantifier_end(pattern, i) if quantifiable else None
            if parsed is None:
                return False
            i, is_unbounded = parsed
            quantifiers += 1
            unbounded += is_unbounded
            if quantifiers > MAX_QUANTIFIERS or unbounded > MAX_UNBOUNDED_QUANTIFIERS:
                return False
            quantifiable = False
            continue
        if ch == "\\":
            end = _escape_end(pattern, i, allow_shorthand=True) if not pattern.startswith("\\b", i) else i + 2
            if end is None:
                return False
            quantifiable = not pattern.startswith("\\b", i)
            i = end
        elif ch == "[":
            end = _class_end(pattern, i)
            if end is None:
                return False
            i, quantifiable = end, True
        elif ch == "(":
            end = _group_end(pattern, i)
            if end is None:
                return False
            i, quantifiable = end, False
        elif ch in ")]}|":
            return False
        elif ch in "^$":
            i, quantifiable = i + 1, False
        else:
            i, quantifiable = i + 1, True
    return True


def _compile(pattern: str) -> "re.Pattern[str] | None":
    try:
        return re.compile(pattern, FLAGS)
    except (re.error, RecursionError, OverflowError):
        return None


def validate_pattern(pattern: str) -> list[RuleProblem]:
    """Empty list when the pattern is inside the grammar and compiles."""
    if _structure_ok(pattern) and _compile(pattern) is not None:
        return []
    return [RuleProblem.BAD_REGEX]


def compile_safe(pattern: str, perf: Probe) -> CompileResult:
    """Validate, compile with fixed flags, then time one search on each probe string."""
    if validate_pattern(pattern):
        return CompileResult(None, (RuleProblem.BAD_REGEX,))
    compiled = _compile(pattern)
    if compiled is None:  # pragma: no cover - validate_pattern already compiled it
        return CompileResult(None, (RuleProblem.BAD_REGEX,))
    for probe in PROBES:
        started = perf()
        compiled.search(probe[:MATCH_WINDOW])
        if perf() - started > PROBE_BUDGET_SECONDS:
            return CompileResult(None, (RuleProblem.BAD_REGEX,))
    return CompileResult(compiled)


def search(compiled: "re.Pattern[str]", normalized_text: str) -> bool:
    """Whether the pattern matches the first MATCH_WINDOW characters of already normalised text."""
    return compiled.search(normalized_text[:MATCH_WINDOW]) is not None

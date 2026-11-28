"""Person-written rules: validated on load, matched on normalised text, fixed templates.

Pure over a mapping (the file I/O lives in `rules_file.py`). Rules never read the comment
itself, only its already-normalised window, and the only text a rule can send is a literal
template plus an allowlisted username. Problems are codes with rule ids, never rule text.
"""

import re
import string
import unicodedata
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as dc_field
from enum import StrEnum
from typing import Any, Final

from feedhelm_mcp.autoreply.commenter import entry_key
from feedhelm_mcp.autoreply.limits import LimitOverrides
from feedhelm_mcp.autoreply.model import MATCH_WINDOW, RuleProblem, SkipReason
from feedhelm_mcp.autoreply.regex_subset import Probe, compile_safe
from feedhelm_mcp.autoreply.regex_subset import search as regex_search
from feedhelm_mcp.autoreply.screens import has_link, normalize, safe_username
from feedhelm_mcp.engage.text import reply_text_problems
from feedhelm_mcp.graph.untrusted import strip_controls

MAX_RULES: Final = 50
MAX_SKIPS: Final = 20
MAX_KEYWORDS: Final = 30
KEYWORD_MIN: Final = 2
KEYWORD_MAX: Final = 60
MAX_REPLIES: Final = 5
REPLY_MAX: Final = 300
NAME_MAX: Final = 60
MAX_AI_BLOCK: Final = 100
USERNAME_PLACEHOLDER: Final = "{username}"

_ID: Final = re.compile(r"[a-z0-9_-]{1,32}")
_ZWJ: Final = "‍"
_FORBIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Zl", "Zp"})
MAX_PEOPLE: Final = 200
PERSON_ENTRY_MAX: Final = 40
LIMIT_MAX_VALUE: Final = 1000
_TOP_KEYS: Final = frozenset(
    {"version", "skip", "rule", "ai_block", "never_reply_if", "only_reply_when", "people", "limits"}
)
_PEOPLE_KEYS: Final = frozenset({"deny", "allow"})
_LIMIT_KEYS: Final = {
    "max_replies_per_person_per_post": "per_post",
    "max_replies_per_person_per_day": "per_day",
    "max_replies_per_person_per_week": "per_week",
    "max_replies_per_post": "max_per_post",
    "thread_cooldown_hours": "cooldown_hours",
}
_RULE_KEYS: Final = frozenset({"id", "name", "any", "regex", "replies"})
_SKIP_KEYS: Final = frozenset({"id", "any"})


@dataclass(frozen=True)
class Problem:
    """A load problem: a code and the rule id it is about (None for file-level problems)."""

    code: RuleProblem
    rule_id: str | None = None


@dataclass(frozen=True)
class SkipRule:
    id: str
    pattern: "re.Pattern[str]"
    accent_insensitive: bool


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    pattern: "re.Pattern[str]"
    accent_insensitive: bool
    replies: tuple[str, ...]


@dataclass(frozen=True)
class People:
    """The person's own lists, as hashed commenter keys (see `commenter.py`)."""

    deny: frozenset[str] = frozenset()
    allow: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RuleSet:
    skips: tuple[SkipRule, ...]
    rules: tuple[Rule, ...]
    ai_block: tuple[str, ...] = ()
    never_words: tuple[str, ...] = ()  # never_reply_if: sent to the person, never answered
    never_pattern: "re.Pattern[str] | None" = None
    only_reply_when: bool = False  # reply only to rule matches; leave everything else to the person
    people: People = dc_field(default_factory=People)
    limits: LimitOverrides = dc_field(default_factory=LimitOverrides)


@dataclass(frozen=True)
class RuleLoad:
    """`rules` is None whenever there is any problem: an invalid file sends nothing."""

    rules: RuleSet | None
    problems: tuple[Problem, ...]


class Outcome(StrEnum):
    NONE = "none"
    SKIP = "skip"
    MATCH = "match"


@dataclass(frozen=True)
class RuleDecision:
    outcome: Outcome
    rule_id: str | None = None
    variant: int | None = None
    template: str | None = None


NO_MATCH: Final = RuleDecision(Outcome.NONE)


def fold(text: str) -> str:
    """Casefold and drop accents so matching ignores case and diacritics."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def has_forbidden_char(text: str) -> bool:
    """True for a control, bidi, zero-width or line-break character (a zero-width joiner is allowed)."""
    return any(_forbidden_char(ch) for ch in text)


def _forbidden_char(ch: str) -> bool:
    return ch != _ZWJ and unicodedata.category(ch) in _FORBIDDEN_CATEGORIES


def template_problems(template: object) -> list[RuleProblem]:
    """Why a reply template is not allowed, as codes (empty list means fine)."""
    if not isinstance(template, str) or not 1 <= len(template) <= REPLY_MAX or reply_text_problems(template):
        return [RuleProblem.BAD_REPLY]
    problems: list[RuleProblem] = []
    normalized = normalize(template)
    if any(_forbidden_char(ch) for ch in template) or "#" in normalized:
        problems.append(RuleProblem.BAD_REPLY)
    if "@" in normalized:
        problems.append(RuleProblem.MENTION_IN_TEMPLATE)
    if has_link(normalized):
        problems.append(RuleProblem.LINK_IN_TEMPLATE)
    try:
        parts = list(string.Formatter().parse(template))
    except ValueError:
        return [*problems, RuleProblem.BAD_PLACEHOLDER]
    for literal, field, spec, conversion in parts:
        braces = "{" in literal or "}" in literal
        bad_field = field is not None and (
            field != "username" or spec not in (None, "") or conversion is not None
        )
        if braces or bad_field:
            problems.append(RuleProblem.BAD_PLACEHOLDER)
            break
    return problems


def render_template(template: str, username: str | None) -> str | SkipReason:
    """Fill `{username}` only from a strictly plain name; otherwise the comment is skipped.

    The template must have passed `template_problems` (load does that).
    """
    if USERNAME_PLACEHOLDER not in template:
        return template
    if username is None or safe_username(username) is None:
        return SkipReason.BAD_USERNAME
    return template.replace(USERNAME_PLACEHOLDER, username)


def _keywords(value: object) -> list[str] | None:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_KEYWORDS:
        return None
    words: list[str] = []
    for item in value:
        if not isinstance(item, str) or not KEYWORD_MIN <= len(item) <= KEYWORD_MAX:
            return None
        folded = fold(item).strip()
        if len(folded) < KEYWORD_MIN or strip_controls(item) != item:
            return None
        words.append(folded)
    return words


def keyword_pattern(words: list[str]) -> "re.Pattern[str]":
    alternation = "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.UNICODE)


def _section(data: Mapping[str, Any], key: str, problems: list[Problem]) -> list[Mapping[str, Any]]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        problems.append(Problem(RuleProblem.BAD_MATCHER))
        return []
    return list(value)


def _rule_id(item: Mapping[str, Any], label: str, seen: set[str], problems: list[Problem]) -> str:
    raw = item.get("id")
    if not isinstance(raw, str) or not _ID.fullmatch(raw):
        problems.append(Problem(RuleProblem.BAD_ID, label))
        return label
    if raw in seen:
        problems.append(Problem(RuleProblem.DUPLICATE_ID, raw))
    seen.add(raw)
    return raw


def _load_matcher(
    item: Mapping[str, Any], rid: str, perf: Probe, problems: list[Problem], *, allow_regex: bool
) -> tuple["re.Pattern[str]", bool] | None:
    has_any, has_regex = "any" in item, "regex" in item
    if has_any == has_regex or (has_regex and not allow_regex):
        problems.append(Problem(RuleProblem.BAD_MATCHER, rid))
        return None
    if has_any:
        words = _keywords(item["any"])
        if words is None:
            problems.append(Problem(RuleProblem.BAD_ANY, rid))
            return None
        return keyword_pattern(words), True
    pattern = item["regex"]
    compiled = compile_safe(pattern, perf) if isinstance(pattern, str) else None
    if compiled is None or compiled.pattern is None:
        problems.append(Problem(RuleProblem.BAD_REGEX, rid))
        return None
    return compiled.pattern, False


def _load_replies(item: Mapping[str, Any], rid: str, problems: list[Problem]) -> tuple[str, ...]:
    replies = item.get("replies")
    if not isinstance(replies, list) or not 1 <= len(replies) <= MAX_REPLIES:
        problems.append(Problem(RuleProblem.BAD_REPLY, rid))
        return ()
    for template in replies:
        for code in dict.fromkeys(template_problems(template)):
            problems.append(Problem(code, rid))
    return tuple(r for r in replies if isinstance(r, str))


def _check_keys(item: Mapping[str, Any], allowed: frozenset[str], rid: str, problems: list[Problem]) -> None:
    if not set(item) <= allowed:
        problems.append(Problem(RuleProblem.BAD_MATCHER, rid))


def _load_name(item: Mapping[str, Any], rid: str, problems: list[Problem]) -> str:
    name = item.get("name", rid)
    if not isinstance(name, str) or not 1 <= len(name) <= NAME_MAX or strip_controls(name) != name:
        problems.append(Problem(RuleProblem.BAD_MATCHER, rid))
        return rid
    return name


def _load_ai_block(entries: list[Mapping[str, Any]], problems: list[Problem]) -> tuple[str, ...]:
    words: list[str] = []
    for entry in entries:
        found = _keywords(entry.get("words")) if set(entry) == {"words"} else None
        if found is None:
            problems.append(Problem(RuleProblem.BAD_ANY, "ai_block"))
            continue
        words.extend(found)
    if len(words) > MAX_AI_BLOCK:
        problems.append(Problem(RuleProblem.BAD_ANY, "ai_block"))
    return tuple(words)


def _load_never(data: Mapping[str, Any], problems: list[Problem]) -> tuple[str, ...]:
    if "never_reply_if" not in data:
        return ()
    words = _keywords(data["never_reply_if"])
    if words is None:
        problems.append(Problem(RuleProblem.BAD_NEVER, "never_reply_if"))
        return ()
    return tuple(words)


def _load_only(data: Mapping[str, Any], problems: list[Problem]) -> bool:
    value = data.get("only_reply_when", False)
    if type(value) is not bool:
        problems.append(Problem(RuleProblem.BAD_ONLY, "only_reply_when"))
        return False
    return value


def _person_list(value: object) -> frozenset[str] | None:
    if not isinstance(value, list) or len(value) > MAX_PEOPLE:
        return None
    keys: set[str] = set()
    for entry in value:
        if not isinstance(entry, str) or len(entry) > PERSON_ENTRY_MAX:
            return None
        key = entry_key(entry)
        if key is None:
            return None
        keys.add(key)
    return frozenset(keys)


def _load_people(data: Mapping[str, Any], problems: list[Problem]) -> People:
    if "people" not in data:
        return People()
    section = data["people"]
    if not isinstance(section, Mapping) or not set(section) <= _PEOPLE_KEYS:
        problems.append(Problem(RuleProblem.BAD_PEOPLE, "people"))
        return People()
    deny, allow = _person_list(section.get("deny", [])), _person_list(section.get("allow", []))
    if deny is None or allow is None:
        problems.append(Problem(RuleProblem.BAD_PEOPLE, "people"))
        return People()
    return People(deny, allow)


def _load_limits(data: Mapping[str, Any], problems: list[Problem]) -> LimitOverrides:
    if "limits" not in data:
        return LimitOverrides()
    section = data["limits"]
    if not isinstance(section, Mapping) or not set(section) <= set(_LIMIT_KEYS):
        problems.append(Problem(RuleProblem.BAD_LIMIT, "limits"))
        return LimitOverrides()
    values: dict[str, int] = {}
    for key, value in section.items():
        if type(value) is not int or not 1 <= value <= LIMIT_MAX_VALUE:
            problems.append(Problem(RuleProblem.BAD_LIMIT, "limits"))
            return LimitOverrides()
        values[_LIMIT_KEYS[key]] = value
    return LimitOverrides(**values)


def load_rules(data: Mapping[str, Any], perf: Probe) -> RuleLoad:
    """Validate a parsed rules mapping in one pass; any problem means no rules at all."""
    problems: list[Problem] = []
    version = data.get("version")
    if type(version) is not int or version != 1:
        problems.append(Problem(RuleProblem.BAD_VERSION))
    if not set(data) <= _TOP_KEYS:
        problems.append(Problem(RuleProblem.BAD_MATCHER))
    skip_items = _section(data, "skip", problems)
    rule_items = _section(data, "rule", problems)
    ai_items = _section(data, "ai_block", problems)
    if len(rule_items) > MAX_RULES or len(skip_items) > MAX_SKIPS:
        problems.append(Problem(RuleProblem.TOO_MANY_RULES))
        return RuleLoad(None, tuple(problems))
    seen: set[str] = set()
    skips: list[SkipRule] = []
    for index, item in enumerate(skip_items, start=1):
        rid = _rule_id(item, f"skip#{index}", seen, problems)
        _check_keys(item, _SKIP_KEYS, rid, problems)
        built = _load_matcher(item, rid, perf, problems, allow_regex=False)
        if built:
            skips.append(SkipRule(rid, built[0], built[1]))
    rules: list[Rule] = []
    for index, item in enumerate(rule_items, start=1):
        rid = _rule_id(item, f"rule#{index}", seen, problems)
        _check_keys(item, _RULE_KEYS, rid, problems)
        name = _load_name(item, rid, problems)
        built = _load_matcher(item, rid, perf, problems, allow_regex=True)
        replies = _load_replies(item, rid, problems)
        if built and replies:
            rules.append(Rule(rid, name, built[0], built[1], replies))
    ai_block = _load_ai_block(ai_items, problems)
    never = _load_never(data, problems)
    only = _load_only(data, problems)
    people = _load_people(data, problems)
    limits = _load_limits(data, problems)
    if problems:
        return RuleLoad(None, tuple(problems))
    return RuleLoad(
        RuleSet(
            tuple(skips),
            tuple(rules),
            ai_block,
            never,
            keyword_pattern(list(never)) if never else None,
            only,
            people,
            limits,
        ),
        (),
    )


def never_hits(rules: RuleSet, normalized_text: str) -> bool:
    """True when the comment has one of the person's never_reply_if words."""
    if rules.never_pattern is None:
        return False
    return rules.never_pattern.search(fold(normalized_text[:MATCH_WINDOW])) is not None


def pattern_hits(pattern: "re.Pattern[str]", accent_insensitive: bool, window: str) -> bool:
    return regex_search(pattern, fold(window) if accent_insensitive else window)


def pick_variant(replies: tuple[str, ...], comment_id: str, previous_variant: int | None) -> int:
    """Deterministic variant from the comment id, stepping past the previously sent one."""
    index = zlib.crc32(comment_id.encode()) % len(replies)
    if len(replies) > 1 and index == previous_variant:
        index = (index + 1) % len(replies)
    return index


def match(
    rules: RuleSet, normalized_text: str, comment_id: str, previous_variant: int | None
) -> RuleDecision:
    """Skip rules first, then rules in file order; the first hit wins; no hit is NONE."""
    window = normalized_text[:MATCH_WINDOW]
    for skip in rules.skips:
        if pattern_hits(skip.pattern, skip.accent_insensitive, window):
            return RuleDecision(Outcome.SKIP, skip.id)
    for rule in rules.rules:
        if pattern_hits(rule.pattern, rule.accent_insensitive, window):
            variant = pick_variant(rule.replies, comment_id, previous_variant)
            return RuleDecision(Outcome.MATCH, rule.id, variant, rule.replies[variant])
    return NO_MATCH

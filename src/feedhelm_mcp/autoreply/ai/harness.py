"""The Tier 3 safety harness: pure checks on a model's draft before it may become sendable.

It limits WHAT CAN LEAVE (short, no link, no mention, no number, no echo of the comment, none of the
person's blocked words, nothing a skip rule would have skipped). It cannot prove a reply is
appropriate. Reasons are codes; neither the draft nor the comment is ever echoed.
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import StrEnum
from typing import Final

from feedhelm_mcp.autoreply import sensitive
from feedhelm_mcp.autoreply.rules import (
    RuleSet,
    SkipRule,
    fold,
    has_forbidden_char,
    keyword_pattern,
    pattern_hits,
)
from feedhelm_mcp.autoreply.screens import has_link, has_mention, normalize
from feedhelm_mcp.engage.text import reply_text_problems

ECHO_LIMIT: Final = 20
BUILTIN_BLOCKED: Final = (
    "suicide",
    "kill yourself",
    "self harm",
    "abuse",
    "lawyer",
    "attorney",
    "lawsuit",
    "refund",
    "diagnose",
    "diagnosis",
    "guaranteed",
    "cure",
    "medication",
)
_PHONE: Final = re.compile(r"(?:\d[\s().-]?){7,}")
_SPELLED_EMAIL: Final = re.compile(r"[a-z0-9._+-]{1,64}\s?(?:\(at\)|\[at\])\s?[a-z0-9-]{1,63}")
_PLAIN_EMAIL: Final = re.compile(r"\w@\w")
_BUILTIN_PATTERN: Final = keyword_pattern([fold(w) for w in BUILTIN_BLOCKED])


class HarnessReason(StrEnum):
    EMPTY = "empty"
    CONTROL = "control"
    TOO_LONG = "too_long"
    LINK = "link"
    MENTION = "mention"
    HASHTAG = "hashtag"
    EMAIL = "email"
    PHONE = "phone"
    BLOCKLIST = "blocklist"
    ECHO = "echo"
    SKIP_RULE = "skip_rule"
    SENSITIVE = "sensitive"


@dataclass(frozen=True)
class HarnessPolicy:
    max_chars: int
    blocked_words: tuple[str, ...] = ()  # the person's ai_block words, already folded
    skips: tuple[SkipRule, ...] = field(default_factory=tuple)

    @classmethod
    def from_rules(cls, max_chars: int, rules: RuleSet | None) -> "HarnessPolicy":
        if rules is None:
            return cls(max_chars)
        return cls(max_chars, rules.ai_block, rules.skips)


def _echoes(draft: str, comment: str) -> bool:
    match = SequenceMatcher(None, draft, comment, autojunk=False).find_longest_match(
        0, len(draft), 0, len(comment)
    )
    return match.size > ECHO_LIMIT


def _blocked(folded: str, policy: HarnessPolicy) -> bool:
    if _BUILTIN_PATTERN.search(folded):
        return True
    return (
        bool(policy.blocked_words) and keyword_pattern(list(policy.blocked_words)).search(folded) is not None
    )


def draft_is_sendable(
    draft: str | None, normalized_comment: str, policy: HarnessPolicy
) -> list[HarnessReason]:
    """Every reason the draft may not be sent (empty list means the checks pass)."""
    if draft is None or not draft.strip():
        return [HarnessReason.EMPTY]
    reasons: list[HarnessReason] = []
    if has_forbidden_char(draft):
        reasons.append(HarnessReason.CONTROL)
    if len(draft) > policy.max_chars or reply_text_problems(draft):
        reasons.append(HarnessReason.TOO_LONG)
    normalized = normalize(draft)
    if has_link(normalized):
        reasons.append(HarnessReason.LINK)
    if has_mention(normalized):
        reasons.append(HarnessReason.MENTION)
    if "#" in normalized:
        reasons.append(HarnessReason.HASHTAG)
    if _PLAIN_EMAIL.search(normalized) or _SPELLED_EMAIL.search(normalized):
        reasons.append(HarnessReason.EMAIL)
    if _PHONE.search(normalized):
        reasons.append(HarnessReason.PHONE)
    folded = fold(normalized)
    if _blocked(folded, policy):
        reasons.append(HarnessReason.BLOCKLIST)
    if _echoes(normalized, normalized_comment):
        reasons.append(HarnessReason.ECHO)
    if any(pattern_hits(skip.pattern, skip.accent_insensitive, normalized) for skip in policy.skips):
        reasons.append(HarnessReason.SKIP_RULE)
    if sensitive.check(normalized_comment) is not None:
        reasons.append(HarnessReason.SENSITIVE)
    return reasons

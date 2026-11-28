"""Shared vocabulary of the comment autopilot: states, reasons, rows, policy, limits.

Comment text is untrusted third-party data. Everything here is a code or a number;
messages for each code live in the catalog under the `autoreply.` prefix.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from feedhelm_mcp.autoreply.ceilings import person_numbers
from feedhelm_mcp.config.settings import Settings

type Tier = Literal["rules", "ai"]


class InboxState(StrEnum):
    SKIPPED = "skipped"
    WAITING = "waiting"
    MATCHED = "matched"
    SENDING = "sending"
    REPLIED = "replied"
    UNKNOWN = "unknown"
    FAILED = "failed"
    HANDLED = "handled"
    DRAFTED = "drafted"


class SkipReason(StrEnum):
    OWN = "own"
    TOO_OLD = "too_old"
    HIDDEN = "hidden"
    LIVE = "live"
    NO_TEXT = "no_text"
    HAS_LINK = "has_link"
    HAS_MENTION = "has_mention"
    BAD_USERNAME = "bad_username"
    ALREADY_REPLIED = "already_replied"
    SKIP_RULE = "skip_rule"
    INBOX_FULL = "inbox_full"
    REPLY_STATE_UNKNOWN = "reply_state_unknown"
    AI_REJECTED = "ai_rejected"
    AI_ERROR = "ai_error"
    PERSON_DENIED = "person_denied"


class NeedsHuman(StrEnum):
    """Why a comment is never answered automatically and is left for the person (the inbox reason is
    `needs_human:<value>`). The first ten are the built-in sensitive screens, always on."""

    CRISIS = "crisis"
    VIOLENCE = "violence"
    HATE = "hate"
    SEXUAL = "sexual"
    PERSONAL_DATA = "personal_data"
    OFF_PLATFORM = "off_platform"
    SPAM = "spam"
    IMPERSONATION = "impersonation"
    ADVICE = "advice"
    POLITICS_RELIGION = "politics_religion"
    PERSON_RULE = "person_rule"  # the person's own never_reply_if words
    SCREENS_UNAVAILABLE = "screens_unavailable"  # the data files failed to load: fail closed


NEEDS_HUMAN_PREFIX: Final = "needs_human:"


def needs_human_reason(code: NeedsHuman) -> str:
    return NEEDS_HUMAN_PREFIX + code.value


REASON_LEFT_FOR_YOU: Final = "left_for_you"
REASON_NOT_ALLOWED: Final = "not_on_allow_list"


class WaitReason(StrEnum):
    INTERVAL = "interval"
    CAP_HOUR = "cap_hour"
    CAP_DAY = "cap_day"
    NOTHING_DUE = "nothing_due"
    PAUSED = "paused"
    HALTED = "halted"
    BLOCKED = "blocked"
    RULES_INVALID = "rules_invalid"


class RuleProblem(StrEnum):
    BAD_VERSION = "bad_version"
    TOO_MANY_RULES = "too_many_rules"
    BAD_ID = "bad_id"
    DUPLICATE_ID = "duplicate_id"
    BAD_MATCHER = "bad_matcher"
    BAD_ANY = "bad_any"
    BAD_REGEX = "bad_regex"
    BAD_REPLY = "bad_reply"
    BAD_PLACEHOLDER = "bad_placeholder"
    LINK_IN_TEMPLATE = "link_in_template"
    MENTION_IN_TEMPLATE = "mention_in_template"
    BAD_FILE = "bad_file"
    BAD_LIMIT = "bad_limit"
    BAD_PEOPLE = "bad_people"
    BAD_NEVER = "bad_never"
    BAD_ONLY = "bad_only"


# Regex subset and matching limits (research "Safe regex strategy"); constants, not settings.
MAX_PATTERN_LENGTH: Final = 80
MAX_QUANTIFIER_BOUND: Final = 20
MAX_UNBOUNDED_QUANTIFIERS: Final = 2
MATCH_WINDOW: Final = 300
SCREEN_WINDOW: Final = 2200
PROBE_BUDGET_SECONDS: Final = 0.05
RULES_FILE_MAX_BYTES: Final = 64 * 1024
STORED_TEXT_MAX: Final = 500


@dataclass(frozen=True)
class InboxRow:
    """One row of `comment_inbox`. `text` and `draft_text` are UNTRUSTED and may be None (purged)."""

    comment_id: str
    media_id: str
    ig_user_id: str
    username_key: str | None
    text: str | None
    text_len: int
    text_sha: str | None
    commented_at: float
    first_seen_at: float
    updated_at: float
    state: InboxState
    reason: str | None = None
    rule_id: str | None = None
    tier: Tier = "rules"
    reply_hash: str | None = None
    draft_text: str | None = None
    intent_at: float | None = None
    replied_at: float | None = None
    reply_id: str | None = None
    attempts: int = 0


@dataclass(frozen=True)
class Intent:
    """A used send slot: when a send was recorded, for which tier and commenter."""

    at: float
    tier: Tier
    username_key: str | None
    media_id: str | None = None


@dataclass(frozen=True)
class AutoreplyPolicy:
    cap_hour: int
    cap_day: int
    min_interval_seconds: int
    per_user_per_day: int
    max_age_seconds: int
    tier: Tier = "rules"
    per_user_per_post: int = 1
    per_user_per_week: int = 3
    max_per_post: int = 5
    thread_cooldown_seconds: int = 24 * 3600

    @classmethod
    def from_settings(cls, settings: Settings, tier: Tier = "rules") -> "AutoreplyPolicy":
        """Caps from settings; the per-person numbers are cut to the hard ceilings in `limits`."""
        person = person_numbers(settings)
        if tier == "ai":
            return cls(
                cap_hour=settings.autoreply_ai_cap_per_hour,
                cap_day=settings.autoreply_ai_cap_per_day,
                min_interval_seconds=settings.autoreply_ai_min_interval_minutes * 60,
                per_user_per_day=person.per_day,
                max_age_seconds=settings.autoreply_max_age_hours * 3600,
                tier="ai",
                per_user_per_post=person.per_post,
                per_user_per_week=person.per_week,
                max_per_post=person.max_per_post,
                thread_cooldown_seconds=person.cooldown_seconds,
            )
        return cls(
            cap_hour=settings.autoreply_cap_per_hour,
            cap_day=settings.autoreply_cap_per_day,
            min_interval_seconds=settings.autoreply_min_interval_minutes * 60,
            per_user_per_day=person.per_day,
            max_age_seconds=settings.autoreply_max_age_hours * 3600,
            tier="rules",
            per_user_per_post=person.per_post,
            per_user_per_week=person.per_week,
            max_per_post=person.max_per_post,
            thread_cooldown_seconds=person.cooldown_seconds,
        )


@dataclass
class AiReport:
    """What one Tier 3 pass did: counts and codes only."""

    inert: bool = False  # a gate was closed: nothing was asked of the model
    drafted: int = 0
    rejected: int = 0
    errors: int = 0
    sent: str | None = None  # the send outcome code
    wait: str | None = None

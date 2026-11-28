"""The hard ceilings for replies to one person, and the settings turned into effective numbers.

The person's rules file may lower or raise these numbers, but never above the ceilings: the code
cuts every value to its ceiling, so a typo cannot turn the helper into something that floods a
commenter. No I/O here.
"""

from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.config.settings import Settings

CEILING_PER_POST: Final = 2
CEILING_PER_DAY: Final = 3
CEILING_PER_WEEK: Final = 7
CEILING_MAX_PER_POST: Final = 10
CEILING_COOLDOWN_HOURS: Final = 168
# Only top-level comments are collected, and a comment that already has our reply is skipped, so the
# helper never answers a reply and a thread can never ping-pong. A constant, not a setting.
MAX_REPLY_DEPTH: Final = 1


@dataclass(frozen=True)
class PersonNumbers:
    per_post: int
    per_day: int
    per_week: int
    max_per_post: int
    cooldown_seconds: int


def clamp(value: int, ceiling: int) -> int:
    return max(1, min(value, ceiling))


def person_numbers(settings: Settings) -> PersonNumbers:
    return PersonNumbers(
        per_post=clamp(settings.autoreply_per_user_per_post, CEILING_PER_POST),
        per_day=clamp(settings.autoreply_per_user_per_day, CEILING_PER_DAY),
        per_week=clamp(settings.autoreply_per_user_per_week, CEILING_PER_WEEK),
        max_per_post=clamp(settings.autoreply_max_per_post, CEILING_MAX_PER_POST),
        cooldown_seconds=clamp(settings.autoreply_thread_cooldown_hours, CEILING_COOLDOWN_HOURS) * 3600,
    )

"""Pure per-person limits: how many automatic replies one commenter (and one post) can get.

Counts come from recorded send intents (any tier), so a send that crashed still used its slot.
The windows are rolling: a day is 24 hours and a week is 7 days. The person's rules file may set
overrides; every value is cut to its hard ceiling here, whatever the file says.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from feedhelm_mcp.autoreply.ceilings import (
    CEILING_COOLDOWN_HOURS,
    CEILING_MAX_PER_POST,
    CEILING_PER_DAY,
    CEILING_PER_POST,
    CEILING_PER_WEEK,
    MAX_REPLY_DEPTH,
    PersonNumbers,
    clamp,
    person_numbers,
)
from feedhelm_mcp.autoreply.commenter import commenter_key
from feedhelm_mcp.autoreply.model import AutoreplyPolicy, InboxRow, Intent

DAY: Final = 86_400
WEEK: Final = 7 * DAY

__all__ = [
    "CEILING_COOLDOWN_HOURS",
    "CEILING_MAX_PER_POST",
    "CEILING_PER_DAY",
    "CEILING_PER_POST",
    "CEILING_PER_WEEK",
    "MAX_REPLY_DEPTH",
    "WEEK",
    "LimitOverrides",
    "PersonNumbers",
    "effective_policy",
    "person_block",
    "person_numbers",
]


@dataclass(frozen=True)
class LimitOverrides:
    """The person's own numbers from the rules file; None keeps the setting."""

    per_post: int | None = None
    per_day: int | None = None
    per_week: int | None = None
    max_per_post: int | None = None
    cooldown_hours: int | None = None


def effective_policy(policy: AutoreplyPolicy, overrides: LimitOverrides | None) -> AutoreplyPolicy:
    """The policy with the person's overrides applied, each cut to its ceiling."""
    if overrides is None:
        return policy
    changes: dict[str, Any] = {}
    if overrides.per_post is not None:
        changes["per_user_per_post"] = clamp(overrides.per_post, CEILING_PER_POST)
    if overrides.per_day is not None:
        changes["per_user_per_day"] = clamp(overrides.per_day, CEILING_PER_DAY)
    if overrides.per_week is not None:
        changes["per_user_per_week"] = clamp(overrides.per_week, CEILING_PER_WEEK)
    if overrides.max_per_post is not None:
        changes["max_per_post"] = clamp(overrides.max_per_post, CEILING_MAX_PER_POST)
    if overrides.cooldown_hours is not None:
        changes["thread_cooldown_seconds"] = clamp(overrides.cooldown_hours, CEILING_COOLDOWN_HOURS) * 3600
    return replace(policy, **changes) if changes else policy


def _same_person(intent: Intent, row: InboxRow) -> bool:
    if row.username_key is None or intent.username_key is None:
        return row.username_key is None and intent.username_key is None
    return commenter_key(intent.username_key) == commenter_key(row.username_key)


def person_block(intents: Sequence[Intent], row: InboxRow, now: float, policy: AutoreplyPolicy) -> str | None:
    """The code of the first limit this reply would break, or None. Pass the last week of intents."""
    mine = [i for i in intents if i.at > now - WEEK and _same_person(i, row)]
    on_post = [i for i in mine if i.media_id == row.media_id]
    if len(on_post) >= policy.per_user_per_post:
        return "per_user_post"
    if any(i.at > now - policy.thread_cooldown_seconds for i in on_post):
        return "thread_cooldown"
    if sum(1 for i in mine if i.at > now - DAY) >= policy.per_user_per_day:
        return "per_user_day"
    if len(mine) >= policy.per_user_per_week:
        return "per_user_week"
    post_total = sum(1 for i in intents if i.at > now - WEEK and i.media_id == row.media_id)
    if post_total >= policy.max_per_post:
        return "per_post_total"
    return None

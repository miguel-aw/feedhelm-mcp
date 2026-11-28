"""Pure pacing: which single comment may be answered now, or how long to wait.

No I/O, no clock access (`now` is a parameter) and no randomness: the interval jitter is derived
from the comment id. All counts come from recorded send intents (any tier), so a send that
crashed still used its slot and the total never exceeds the rule caps. One pick per call.
"""

import math
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.autoreply.limits import person_block
from feedhelm_mcp.autoreply.model import AutoreplyPolicy, InboxRow, InboxState, Intent, WaitReason
from feedhelm_mcp.safety.caps import DAY_SECONDS, HOUR_SECONDS, wait_for_times

JITTER_PERCENT_SPAN: Final = 30


@dataclass(frozen=True)
class Pick:
    row: InboxRow


@dataclass(frozen=True)
class Wait:
    reason: WaitReason
    seconds: int


def jittered_interval(comment_id: str, base_seconds: int) -> float:
    return base_seconds * (1 + (zlib.crc32(comment_id.encode()) % JITTER_PERCENT_SPAN) / 100)


def per_user_count(intents: Sequence[Intent], username_key: str | None, now: float) -> int:
    return sum(1 for i in intents if i.username_key == username_key and i.at > now - DAY_SECONDS)


def expired_rows(rows: Sequence[InboxRow], now: float, policy: AutoreplyPolicy) -> list[str]:
    """Ids of waiting, matched or drafted rows now beyond the answer window (to be marked too_old)."""
    open_states = (InboxState.WAITING, InboxState.MATCHED, InboxState.DRAFTED)
    return [
        r.comment_id for r in rows if r.state in open_states and now - r.commented_at > policy.max_age_seconds
    ]


def pick_next(
    matched: Sequence[InboxRow], intents: Sequence[Intent], now: float, policy: AutoreplyPolicy
) -> Pick | Wait:
    candidates = sorted(
        (
            r
            for r in matched
            if r.state is InboxState.MATCHED
            and now - r.commented_at <= policy.max_age_seconds
            and person_block(intents, r, now, policy) is None
        ),
        key=lambda r: (r.commented_at, r.comment_id),
    )
    if not candidates:
        return Wait(WaitReason.NOTHING_DUE, 0)
    chosen = candidates[0]
    times = sorted(i.at for i in intents)
    if times:
        remaining = jittered_interval(chosen.comment_id, policy.min_interval_seconds) - (now - times[-1])
        if remaining > 0:
            return Wait(WaitReason.INTERVAL, max(1, math.ceil(remaining)))
    for reason, window, limit in (
        (WaitReason.CAP_HOUR, HOUR_SECONDS, policy.cap_hour),
        (WaitReason.CAP_DAY, DAY_SECONDS, policy.cap_day),
    ):
        wait = wait_for_times(times, now, window, limit)
        if wait is not None:
            return Wait(reason, wait)
    return Pick(chosen)

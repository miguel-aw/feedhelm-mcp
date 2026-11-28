"""Messaging window table and verdict. Pure: fails closed on every unclear case.

Only the standard 24 hour window is offered. Sources (fetched during research):
  https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/messaging-api
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal


@dataclass(frozen=True)
class WindowRule:
    key: str
    hours: int
    offered: bool
    note_key: str


WINDOW_RULES: Final[dict[str, WindowRule]] = {
    "standard": WindowRule("standard", 24, True, "limits.dm_window_standard"),
    "human_agent": WindowRule("human_agent", 168, False, "limits.dm_human_agent"),
    "click_to_direct_ad": WindowRule("click_to_direct_ad", 168, False, "limits.dm_ctd_ad"),
    "private_reply": WindowRule("private_reply", 168, False, "limits.private_reply"),
}
STANDARD_WINDOW_HOURS: Final = WINDOW_RULES["standard"].hours


@dataclass(frozen=True)
class DmFact:
    created_time: datetime | None
    from_me: bool | None


@dataclass(frozen=True)
class WindowVerdict:
    state: Literal["open", "closed", "unknown"]
    closes_at: datetime | None = None


def _require_aware(value: datetime | None) -> None:
    if value is not None and value.tzinfo is None:
        raise ValueError("naive datetime")


def _newest_inbound(facts: Sequence[DmFact]) -> DmFact | None:
    inbound = [f for f in facts if f.from_me is False]
    if any(f.created_time is None for f in inbound):
        return DmFact(created_time=None, from_me=False)
    return max(inbound, key=lambda f: f.created_time, default=None)  # type: ignore[arg-type, return-value]


def _unknown_sender_is_newer(facts: Sequence[DmFact], anchor: datetime) -> bool:
    return any(f.from_me is None and (f.created_time is None or f.created_time > anchor) for f in facts)


def window_verdict(facts: Sequence[DmFact], *, now: datetime, margin_s: int) -> WindowVerdict:
    """open only if the newest inbound message is younger than 24 h minus the margin."""
    _require_aware(now)
    if margin_s < 0:
        raise ValueError("negative margin")
    for fact in facts:
        _require_aware(fact.created_time)
    anchor = _newest_inbound(facts)
    if anchor is None:
        return WindowVerdict("closed")
    if anchor.created_time is None:
        return WindowVerdict("unknown")
    if _unknown_sender_is_newer(facts, anchor.created_time):
        return WindowVerdict("unknown")
    if anchor.created_time > now + timedelta(seconds=margin_s):
        return WindowVerdict("unknown")
    closes_at = anchor.created_time + timedelta(hours=STANDARD_WINDOW_HOURS)
    if now >= closes_at - timedelta(seconds=margin_s):
        return WindowVerdict("closed", closes_at)
    return WindowVerdict("open", closes_at)

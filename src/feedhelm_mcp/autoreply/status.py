"""The autopilot's health as one pure value; the readers (database, rules, helper probe) live in the shell.

Counts, times and rule ids only: no comment text, no username, no rule or reply text.
"""

from dataclasses import dataclass
from typing import Final, Literal

from feedhelm_mcp.autoreply.digest import DigestCounts

type RulesState = Literal["ok", "missing", "invalid"]
type AiMode = Literal["off", "draft", "send"]

STALE_AFTER_INTERVALS: Final = 3


@dataclass(frozen=True)
class AutoreplyStatus:
    enabled: bool  # the consent row exists
    paused: bool  # flag file or database switch
    halted: bool  # the account-lock halt shared with scheduled posts
    rules: RulesState
    rule_ids: tuple[str, ...]  # ids of rules with a problem (never rule text)
    helper_installed: bool
    last_poll_at: float | None
    poll_interval_seconds: int
    counts: DigestCounts
    ai: AiMode = "off"


def health(status: AutoreplyStatus, now: float) -> str:
    """The catalog key that tells the person how the autopilot is doing, worst problem first."""
    if not status.enabled:
        return "doctor.autoreply.off"
    if status.halted:
        return "doctor.autoreply.halted"
    if status.rules == "invalid":
        return "doctor.autoreply.rules_invalid"
    if not status.helper_installed:
        return "doctor.autoreply.no_runner"
    if status.paused:
        return "doctor.autoreply.paused"
    if status.rules == "missing":
        return "doctor.autoreply.rules_missing"
    if status.last_poll_at is None:
        return "doctor.autoreply.first_check"
    if now - status.last_poll_at > STALE_AFTER_INTERVALS * status.poll_interval_seconds:
        return "doctor.autoreply.stale"
    if status.ai != "off":
        return "doctor.autoreply.ai_on"
    return "doctor.autoreply.pass"

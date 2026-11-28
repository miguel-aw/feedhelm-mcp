"""The gates of one autoreply pass, in order, decided before any Graph call.

Pure over plain inputs so every gate is a one-line test. The runner halt and the timed block are
the very ones scheduling uses; the kill switch is the stat-based one from `killswitch`.
"""

from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from feedhelm_mcp.autoreply.killswitch import KEY_ENABLED_AT, paused
from feedhelm_mcp.autoreply.store import AutoreplyStore

CAPABILITY = "comments"


class GateReason(StrEnum):
    OFF = "off"  # no consent: the feature was never turned on
    PAUSED = "paused"
    HALTED = "halted"  # the account lock halt shared with scheduling
    BLOCKED = "blocked"  # a timed rate-limit or cap block
    NO_CAPABILITY = "no_capability"
    NO_TOKEN = "no_token"  # noqa: S105 - a label, not a secret


def autoreply_gate(
    *,
    capabilities: Sequence[str],
    token_source: str | None,
    ig_user_id: str | None,
    store: AutoreplyStore | None,
    state_dir: Path,
    halted: bool,
    blocked: bool,
) -> GateReason | None:
    """The first reason the pass must stop now, or None when it may go on."""
    if store is None or store.kv_get(KEY_ENABLED_AT) is None:
        return GateReason.OFF
    if paused(state_dir, store, runner_halted=False):
        return GateReason.PAUSED
    if halted:
        return GateReason.HALTED
    if blocked:
        return GateReason.BLOCKED
    if CAPABILITY not in capabilities:
        return GateReason.NO_CAPABILITY
    if token_source is None or not ig_user_id:
        return GateReason.NO_TOKEN
    return None

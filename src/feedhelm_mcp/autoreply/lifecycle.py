"""Turn the comment autopilot on, off and away: consent, status and complete removal.

Pure-ish: the clock and the filesystem come in as arguments, nothing here prints or asks. The
command line (`cli/autoreply.py`) and the setup step both call these functions, so the two ways
in behave the same. Message keys only, never prose.

Consent is one row (`enabled_at`) in the autopilot's own database. Disabling deletes that row and
keeps the data; removal deletes the whole folder and the rules file but never the audit log.
"""

import contextlib
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal, Protocol

from feedhelm_mcp.autoreply.digest import DigestCounts
from feedhelm_mcp.autoreply.killswitch import KEY_ENABLED_AT, KEY_PAUSED, pause, paused
from feedhelm_mcp.autoreply.paths import autoreply_dir, consent_exists, rules_path
from feedhelm_mcp.autoreply.rules_file import RulesFileReader
from feedhelm_mcp.autoreply.state_keys import KEY_AI_MODE, KEY_AI_OPTIN_AT, KEY_LAST_POLL_AT
from feedhelm_mcp.autoreply.status import AiMode, AutoreplyStatus
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits

DAY_SECONDS: Final = 86400
_PRIVATE_FILE_MODE: Final = 0o600

KEY_NEEDS_COMMENTS: Final = "autoreply.cli.needs_comments"
KEY_NEEDS_TOKEN: Final = "autoreply.cli.needs_token"  # noqa: S105 - a message key, not a secret
KEY_NEEDS_HELPER: Final = "autoreply.cli.needs_helper"
KEY_NEEDS_RULES: Final = "autoreply.cli.needs_rules"

type RulesStatus = Literal["ok", "missing", "invalid"]
type SnapshotState = Literal["off", "on", "paused", "halted"]


@dataclass(frozen=True)
class Preconditions:
    """What must hold before the autopilot may be turned on (each a plain yes or no)."""

    comments_capability: bool
    token_saved: bool
    helper_installed: bool
    rules: RulesStatus


def blockers(pre: Preconditions) -> tuple[str, ...]:
    """Catalog keys naming what is missing, in the order a person should fix it. A missing rules
    file is not a blocker (a template is written); an invalid one is."""
    found: list[str] = []
    if not pre.comments_capability:
        found.append(KEY_NEEDS_COMMENTS)
    if not pre.token_saved:
        found.append(KEY_NEEDS_TOKEN)
    if not pre.helper_installed:
        found.append(KEY_NEEDS_HELPER)
    if pre.rules == "invalid":
        found.append(KEY_NEEDS_RULES)
    return tuple(found)


class EnableResult(StrEnum):
    ENABLED = "enabled"
    ALREADY_ON = "already_on"


@dataclass(frozen=True)
class EnableReport:
    result: EnableResult
    template_written: bool


def is_enabled(state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> bool:
    """True when consent is recorded. Looks only when the database exists; creates nothing."""
    if not consent_exists(state_dir):
        return False
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        return store.kv_get(KEY_ENABLED_AT) is not None
    finally:
        store.close()


def write_template_if_absent(path: Path, text: str) -> bool:
    """Create the rules file with `text` only when nothing is there (never follows a link, never
    overwrites). True when a file was written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, _PRIVATE_FILE_MODE)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return True


def enable(
    state_dir: Path,
    config_dir: Path,
    clock: Callable[[], float],
    limits: StoreLimits,
    template: str,
) -> EnableReport:
    """Record the person's consent and make sure a rules file exists. Call only after consent."""
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        if store.kv_get(KEY_ENABLED_AT) is not None:
            return EnableReport(EnableResult.ALREADY_ON, template_written=False)
        written = write_template_if_absent(rules_path(config_dir), template)
        store.kv_set(KEY_ENABLED_AT, str(clock()))
        return EnableReport(EnableResult.ENABLED, template_written=written)
    finally:
        store.close()


def disable(state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> bool:
    """Withdraw consent and keep every row. True when something was on."""
    if not consent_exists(state_dir):
        return False
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        was_on = store.kv_get(KEY_ENABLED_AT) is not None
        store.kv_delete(KEY_ENABLED_AT)
        return was_on
    finally:
        store.close()


@dataclass(frozen=True)
class Snapshot:
    """What `autoreply status` shows. Counts and times only, never comment text."""

    state: SnapshotState
    last_poll_at: float | None
    counts: DigestCounts
    rules: RulesStatus
    ai: AiMode = "off"


_EMPTY: Final = DigestCounts(0, 0, 0, 0)


@dataclass(frozen=True)
class _Facts:
    enabled: bool
    paused: bool
    last_poll_at: float | None
    counts: DigestCounts
    ai_optin: bool
    ai_mode: str | None


def _facts(state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> _Facts | None:
    """The stored facts, or None when the database does not exist (nothing is created either way)."""
    if not consent_exists(state_dir):
        return None
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        if store.kv_get(KEY_ENABLED_AT) is None:
            return _Facts(False, False, None, _EMPTY, False, None)
        raw = store.kv_get(KEY_LAST_POLL_AT)
        return _Facts(
            enabled=True,
            paused=paused(state_dir, store, runner_halted=False),
            last_poll_at=float(raw) if raw is not None else None,
            counts=store.counts(clock() - DAY_SECONDS),
            ai_optin=store.kv_get(KEY_AI_OPTIN_AT) is not None,
            ai_mode=store.kv_get(KEY_AI_MODE),
        )
    finally:
        store.close()


def _ai_mode(facts: _Facts, ai_capability: bool) -> AiMode:
    """The Tier 3 mode that would run: both opt-ins (the capability and the typed phrase) must hold."""
    if not (facts.enabled and ai_capability and facts.ai_optin):
        return "off"
    return "send" if facts.ai_mode == "send" else "draft"


def snapshot(
    state_dir: Path,
    clock: Callable[[], float],
    limits: StoreLimits,
    *,
    runner_halted: bool,
    rules: RulesStatus,
    ai_capability: bool = False,
) -> Snapshot:
    """Read the state without creating anything: off when the database or the consent is absent."""
    facts = _facts(state_dir, clock, limits)
    if facts is None or not facts.enabled:
        return Snapshot("off", None, _EMPTY, rules)
    ai = _ai_mode(facts, ai_capability)
    if runner_halted:
        return Snapshot("halted", facts.last_poll_at, facts.counts, rules, ai)
    return Snapshot("paused" if facts.paused else "on", facts.last_poll_at, facts.counts, rules, ai)


def read_rules(config_dir: Path) -> tuple[RulesStatus, tuple[str, ...]]:
    """The rules file's status and the ids of rules with a problem (never any rule text)."""
    result = RulesFileReader(time.perf_counter).read(rules_path(config_dir))
    ids = tuple(dict.fromkeys(p.rule_id for p in result.problems if p.rule_id))
    return result.status, ids


def read_status(
    state_dir: Path,
    clock: Callable[[], float],
    limits: StoreLimits,
    *,
    runner_halted: bool,
    rules: RulesStatus,
    rule_ids: tuple[str, ...],
    helper_installed: bool,
    poll_interval_seconds: int,
    ai_capability: bool,
) -> AutoreplyStatus | None:
    """The doctor's view, or None when the feature was never turned on (no database: nothing is built)."""
    facts = _facts(state_dir, clock, limits)
    if facts is None:
        return None
    ai = _ai_mode(facts, ai_capability)
    return AutoreplyStatus(
        enabled=facts.enabled,
        paused=facts.paused,
        halted=runner_halted and facts.enabled,
        rules=rules,
        rule_ids=rule_ids,
        helper_installed=helper_installed,
        last_poll_at=facts.last_poll_at,
        poll_interval_seconds=poll_interval_seconds,
        counts=facts.counts,
        ai=ai,
    )


def enable_ai(
    state_dir: Path, clock: Callable[[], float], limits: StoreLimits, mode: Literal["draft", "send"]
) -> bool:
    """Record the typed-phrase consent and its mode. False when the autopilot itself is not on."""
    if not is_enabled(state_dir, clock, limits):
        return False
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        store.kv_set(KEY_AI_MODE, mode)
        store.kv_set(KEY_AI_OPTIN_AT, str(clock()))
    finally:
        store.close()
    return True


def disable_ai(state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> None:
    """Withdraw the AI consent at once (both rows). Creates nothing when the feature never existed."""
    if not consent_exists(state_dir):
        return
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        store.kv_delete(KEY_AI_OPTIN_AT)
        store.kv_delete(KEY_AI_MODE)
    finally:
        store.close()


def pause_now(state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> bool:
    """Set the kill switch. False (and nothing created) when the feature is off."""
    if not is_enabled(state_dir, clock, limits):
        return False
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        pause(state_dir, store)
    finally:
        store.close()
    return True


def is_paused(state_dir: Path, clock: Callable[[], float], limits: StoreLimits) -> bool:
    if not consent_exists(state_dir):
        return False
    store = AutoreplyStore.open(state_dir, clock, limits)
    try:
        return store.kv_get(KEY_PAUSED) is not None or paused(state_dir, store, runner_halted=False)
    finally:
        store.close()


# removal


class RemoveFs(Protocol):
    """The two filesystem calls removal needs (the setup `Fs` port satisfies it)."""

    def remove(self, path: Path) -> bool: ...

    def remove_tree(self, path: Path, *, inside: Path) -> bool: ...


class RemoveOutcome(StrEnum):
    REMOVED = "removed"
    NOTHING = "nothing"
    REFUSED = "refused"


@dataclass(frozen=True)
class RemovePreview:
    rows: int
    rules_file: bool
    folder: bool

    @property
    def anything(self) -> bool:
        return self.rows > 0 or self.rules_file or self.folder


def _is_link(path: Path) -> bool:
    with contextlib.suppress(OSError):
        return path.is_symlink()
    return True


def preview_removal(
    state_dir: Path, config_dir: Path, clock: Callable[[], float], limits: StoreLimits
) -> RemovePreview:
    """What removal would delete, counted without creating anything."""
    folder = autoreply_dir(state_dir)
    rows = 0
    if consent_exists(state_dir):
        store = AutoreplyStore.open(state_dir, clock, limits)
        try:
            rows = store.count_rows()
        finally:
            store.close()
    present = _is_link(folder) or folder.exists()
    rules = rules_path(config_dir)
    return RemovePreview(rows=rows, rules_file=_is_link(rules) or rules.exists(), folder=present)


def remove_everything(fs: RemoveFs, state_dir: Path, config_dir: Path) -> RemoveOutcome:
    """Delete the autopilot folder (database with its wal and shm, flag and lock, consent rows) and
    the rules file. The audit log is outside the folder and stays. A link anywhere refuses the
    whole removal before anything is deleted."""
    folder = autoreply_dir(state_dir)
    rules = rules_path(config_dir)
    if _is_link(folder) or _is_link(rules):
        return RemoveOutcome.REFUSED
    try:
        removed_folder = fs.remove_tree(folder, inside=state_dir)
        removed_rules = fs.remove(rules)
    except OSError:
        return RemoveOutcome.REFUSED
    return RemoveOutcome.REMOVED if removed_folder or removed_rules else RemoveOutcome.NOTHING

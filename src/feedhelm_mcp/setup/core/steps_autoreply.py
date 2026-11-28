"""The AUTOREPLY wizard step: offered only after a healthy runner step, never enabled by yes-defaults."""

from collections.abc import Callable
from typing import Final

from feedhelm_mcp.setup.core.autoreply_hook import AutoreplyEnabler, EnableOutcome
from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.ports import Environment
from feedhelm_mcp.setup.core.steps_network import skipped

type SelectEnabler = Callable[[str], AutoreplyEnabler]

KEY_DONE: Final = "setup.autoreply.done"
KEY_REFRESHED: Final = "setup.autoreply.refreshed"
KEY_FAILED: Final = "setup.autoreply.failed"
KEY_NOT_HERE: Final = "setup.autoreply.not_available_here"
KEY_DECLINED: Final = "setup.autoreply.skipped"
KEY_YES_DEFAULTS: Final = "setup.autoreply.not_enabled_yes_defaults"
KEY_NEEDS_HELPER: Final = "setup.autoreply.needs_helper"


def _outcome(result: EnableOutcome, *, dry_run: bool) -> StepResult:
    fields = {"dry_run": True} if dry_run else {}
    if result is EnableOutcome.ENABLED:
        return StepResult(StepId.AUTOREPLY, Outcome.DONE, KEY_DONE, fields)
    if result is EnableOutcome.ALREADY_ON:
        return StepResult(StepId.AUTOREPLY, Outcome.UNCHANGED, KEY_REFRESHED, fields)
    return StepResult(StepId.AUTOREPLY, Outcome.FAILED, KEY_FAILED, fields)


def step_autoreply(
    env: Environment,
    *,
    assume_yes: bool,
    dry_run: bool,
    runner_failed: bool,
    select: SelectEnabler,
    consent: Callable[[], bool],
) -> StepResult:
    """Ask once (default no) and enable once. With yes-defaults nobody is asked, so an existing
    enablement is only refreshed and a fresh one is left for a run that can ask."""
    if runner_failed:
        return skipped(StepId.AUTOREPLY, KEY_NEEDS_HELPER)
    enabler = select(env.platform)
    if not enabler.platforms:
        return skipped(StepId.AUTOREPLY, KEY_NOT_HERE)
    if assume_yes:
        if not enabler.is_enabled():
            return skipped(StepId.AUTOREPLY, KEY_YES_DEFAULTS)
        return _outcome(enabler.refresh(dry_run=dry_run), dry_run=dry_run)
    if (missing := enabler.blockers()) and not enabler.is_enabled():
        return skipped(StepId.AUTOREPLY, missing[0])
    if not consent():
        return skipped(StepId.AUTOREPLY, KEY_DECLINED)
    return _outcome(enabler.enable(dry_run=dry_run), dry_run=dry_run)

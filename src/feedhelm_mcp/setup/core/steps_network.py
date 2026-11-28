"""The only setup steps that touch the network: one verify, one doctor, then the runner hook.

Rules, with no exceptions:
- each service is called exactly once; nothing here repeats, waits or loops;
- doctor runs after ANY verify result that is not a lock, and is skipped only on a lock
  (Meta code 200, subcode 5258005), because a second call can make the pause longer;
- the verified read reports only the username and the media count.
Services arrive as injected async callables so tests count calls and never reach Meta.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.services.account import VerifyReport
from feedhelm_mcp.services.doctor import LOCK_FIX_KEY, CheckStatus, DoctorReport
from feedhelm_mcp.setup.core.model import Outcome, SetupChoices, StepId, StepResult
from feedhelm_mcp.setup.core.ports import Environment
from feedhelm_mcp.setup.core.runner_hook import InstallOutcome, RunnerInstaller, RunnerPlan

DEFAULT_LOCK_MINUTES: Final = 15
DETAIL_LIMIT: Final = 200
NOTE_STATUSES: Final = (CheckStatus.WARN, CheckStatus.FAIL)

type VerifyFn = Callable[[], Awaitable[VerifyReport]]
type DoctorFn = Callable[[], Awaitable[DoctorReport]]
type SelectInstaller = Callable[[str], RunnerInstaller]


@dataclass(frozen=True)
class DoctorNote:
    """One doctor warning or failure, kept as keys and small fields for the summary."""

    check_id: str
    message_key: str
    fix_key: str | None
    fields: Mapping[str, str | int]


def skipped(step: StepId, message_key: str) -> StepResult:
    return StepResult(step, Outcome.SKIPPED, message_key)


def _failed_to_run(step: StepId, key: str, exc: Exception, redact: Callable[[str], str]) -> StepResult:
    detail = redact(f"{type(exc).__name__}: {exc}")[:DETAIL_LIMIT]
    return StepResult(step, Outcome.FAILED, key, {"detail": detail})


def _locked(step: StepId, key: str, minutes: int | None) -> StepResult:
    fields = {"locked": True, "minutes": minutes or DEFAULT_LOCK_MINUTES}
    return StepResult(step, Outcome.FAILED, key, fields, fix_key=LOCK_FIX_KEY)


async def step_verify(verify_fn: VerifyFn, redact: Callable[[str], str]) -> StepResult:
    try:
        report = await verify_fn()
    except Exception as exc:  # the person gets one safe line, never a traceback
        return _failed_to_run(StepId.VERIFY, "setup.verify.error", exc, redact)
    if report.hint_key == LOCK_FIX_KEY:
        return _locked(StepId.VERIFY, "setup.verify.locked", report.wait_minutes)
    if report.missing:
        fields: dict[str, object] = {"missing": ",".join(report.missing)}
        return StepResult(StepId.VERIFY, Outcome.NEEDS_PERSON, "setup.verify.missing", fields)
    if report.ok:
        shown = {"username": report.username, "media_count": report.media_count}
        return StepResult(StepId.VERIFY, Outcome.DONE, "setup.verify.ok", shown)
    details = {"support_details": report.support_details} if report.support_details else {}
    return StepResult(StepId.VERIFY, Outcome.FAILED, "setup.verify.failed", details, fix_key=report.hint_key)


def _lock_minutes(report: DoctorReport) -> int | None:
    for check in report.checks:
        minutes = check.fields.get("minutes")
        if check.fix_key == LOCK_FIX_KEY and isinstance(minutes, int):
            return minutes
    return None


async def step_doctor(doctor_fn: DoctorFn, redact: Callable[[str], str]) -> StepResult:
    try:
        report = await doctor_fn()
    except Exception as exc:  # the person gets one safe line, never a traceback
        return _failed_to_run(StepId.DOCTOR, "setup.doctor.error", exc, redact)
    if report.locked:
        return _locked(StepId.DOCTOR, "setup.doctor.locked", _lock_minutes(report))
    notes = tuple(
        DoctorNote(c.id, c.message_key, c.fix_key, dict(c.fields))
        for c in report.checks
        if c.status in NOTE_STATUSES
    )
    failed = any(c.status is CheckStatus.FAIL for c in report.checks)
    if failed:
        return StepResult(StepId.DOCTOR, Outcome.FAILED, "setup.doctor.problems", {"notes": notes})
    key = "setup.doctor.warnings" if notes else "setup.doctor.ok"
    return StepResult(StepId.DOCTOR, Outcome.DONE, key, {"notes": notes})


async def run_network_steps(
    verify_fn: VerifyFn, doctor_fn: DoctorFn, redact: Callable[[str], str]
) -> tuple[list[StepResult], bool]:
    """One verify, then one doctor unless verify hit the lock. Returns (results, locked)."""
    verify = await step_verify(verify_fn, redact)
    if verify.fields.get("locked"):
        return [verify, skipped(StepId.DOCTOR, "setup.network.skipped_lock")], True
    doctor = await step_doctor(doctor_fn, redact)
    return [verify, doctor], bool(doctor.fields.get("locked"))


def skipped_network_steps(message_key: str) -> list[StepResult]:
    return [skipped(StepId.VERIFY, message_key), skipped(StepId.DOCTOR, message_key)]


_RUNNER_RESULTS: Final[Mapping[InstallOutcome, tuple[Outcome, str]]] = {
    InstallOutcome.INSTALLED: (Outcome.DONE, "setup.runner.installed"),
    InstallOutcome.ALREADY_INSTALLED: (Outcome.UNCHANGED, "setup.runner.unchanged"),
    InstallOutcome.NOT_AVAILABLE_YET: (Outcome.SKIPPED, "setup.runner.later"),
    InstallOutcome.NEEDS_PERSON: (Outcome.NEEDS_PERSON, "setup.runner.needs_person"),
    InstallOutcome.FAILED: (Outcome.FAILED, "setup.runner.failed"),
}


def runner_result(outcome: InstallOutcome) -> tuple[Outcome, str]:
    """The step outcome and the plain message key for what an installer answered."""
    return _RUNNER_RESULTS[outcome]


def step_runner(
    env: Environment,
    choices: SetupChoices,
    plan: RunnerPlan,
    select: SelectInstaller,
    consent: Callable[[], bool] | None = None,
) -> StepResult:
    """Runner hook: pick the installer for this platform once, ask the person once, install once.

    A real installer is never run without a yes. With `--yes-defaults` nobody is asked, so an
    existing install is only refreshed and a fresh one is left for a run that can ask.
    """
    installer = select(env.platform)
    if installer.platforms:
        if choices.assume_yes:
            if not installer.status().installed:
                return skipped(StepId.RUNNER, "setup.runner.not_installed_yes_defaults")
        elif consent is not None and not consent():
            return skipped(StepId.RUNNER, "setup.runner.declined")
    outcome, key = _RUNNER_RESULTS[installer.install(plan, dry_run=choices.dry_run)]
    return StepResult(StepId.RUNNER, outcome, key)

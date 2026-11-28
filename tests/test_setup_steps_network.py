"""Network steps: exactly one verify, one doctor, stop on a lock, no retries, runner hook called once.

RULE (single, no exceptions): doctor runs exactly once after ANY verify result that is not a
lock (success, token invalid, missing permission, network error alike). It is skipped only
when verify reported a lock (code 200 subcode 5258005).
"""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.errors import ErrorKind
from feedhelm_mcp.services.account import VerifyReport, run_verify
from feedhelm_mcp.services.doctor import CheckResult, CheckStatus, DoctorReport
from feedhelm_mcp.setup.core.model import Outcome, StepId
from feedhelm_mcp.setup.core.runner_hook import InstallOutcome, InstallProbe, NoopRunnerInstaller, RunnerPlan
from feedhelm_mcp.setup.core.steps_network import (
    run_network_steps,
    step_doctor,
    step_runner,
    step_verify,
)
from tests.fakes.graph_fixtures import error_body
from tests.fakes.setup_fakes import FakeEnvironment, make_choices

APP_ID = "1234567890"
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
PLAN = RunnerPlan(
    program=("/abs/bin/feedhelm", "runner", "tick"),
    config_path=Path("/abs/config/config.toml"),
    state_dir=Path("/abs/state/runner"),
    log_path=Path("/abs/state/runner/runner.log"),
)
CANARY = "CANARY-SECRET-77aa"


def redact(text: str) -> str:
    return text.replace(CANARY, "***")


class Counter:
    """An async callable returning a scripted value (or raising it) and counting calls."""

    def __init__(self, result: object) -> None:
        self.result = result
        self.calls = 0

    async def __call__(self) -> object:
        self.calls += 1
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


GOOD = VerifyReport(ok=True, username="example_account", media_count=3, token_valid=True)
LOCKED = VerifyReport(
    ok=False,
    hint_key="fix.account_locked",
    problem_kind=ErrorKind.ACCOUNT_LOCKED,
    retry_after_minutes=20,
    support_details="code 200/5258005",
)
LOCKED_NO_MINUTES = VerifyReport(ok=False, hint_key="fix.account_locked")
TOKEN_INVALID = VerifyReport(
    ok=False, token_valid=False, hint_key="fix.token_invalid", problem_kind=ErrorKind.TOKEN_INVALID
)
NO_PERMISSION = VerifyReport(ok=False, hint_key="fix.permission_missing", token_valid=True)
MISSING = VerifyReport(missing=["app_id"])


def check(check_id: str, status: CheckStatus, **kw: object) -> CheckResult:
    return CheckResult(id=check_id, status=status, message_key=f"doctor.{check_id}.x", **kw)  # type: ignore[arg-type]


DOCTOR_OK = DoctorReport(checks=[check("token", CheckStatus.PASS), check("account", CheckStatus.PASS)])
DOCTOR_WARN = DoctorReport(
    checks=[
        check("token", CheckStatus.PASS),
        check("permissions", CheckStatus.WARN, fields={"missing_read": "x=comments"}),
    ]
)
DOCTOR_FAIL = DoctorReport(
    checks=[check("app_credentials", CheckStatus.FAIL, fix_key="doctor.fix.app_credentials")]
)
DOCTOR_LOCKED = DoctorReport(
    checks=[check("token", CheckStatus.FAIL, fix_key="fix.account_locked", fields={"minutes": 12})]
)


# --- verify ---


async def test_verify_calls_once_and_reports_only_username_and_media_count() -> None:
    verify = Counter(GOOD)
    result = await step_verify(verify, redact)
    assert verify.calls == 1
    assert result.step is StepId.VERIFY and result.outcome is Outcome.DONE
    assert result.fields == {"username": "example_account", "media_count": 3}


async def test_verify_lock_fails_with_minutes() -> None:
    result = await step_verify(Counter(LOCKED), redact)
    assert result.outcome is Outcome.FAILED
    assert result.fix_key == "fix.account_locked"
    assert result.fields["locked"] is True and result.fields["minutes"] == 20


async def test_verify_lock_defaults_to_fifteen_minutes() -> None:
    result = await step_verify(Counter(LOCKED_NO_MINUTES), redact)
    assert result.fields["minutes"] == 15


async def test_verify_other_failure_shows_the_report_hint() -> None:
    result = await step_verify(Counter(TOKEN_INVALID), redact)
    assert result.outcome is Outcome.FAILED
    assert result.fix_key == "fix.token_invalid"
    assert "locked" not in result.fields


async def test_verify_missing_config_needs_a_person() -> None:
    result = await step_verify(Counter(MISSING), redact)
    assert result.outcome is Outcome.NEEDS_PERSON
    assert result.fields["missing"] == "app_id"


async def test_verify_exception_is_a_redacted_failure_and_not_called_again() -> None:
    verify = Counter(RuntimeError(f"boom {CANARY}"))
    result = await step_verify(verify, redact)
    assert verify.calls == 1
    assert result.outcome is Outcome.FAILED
    assert CANARY not in repr(result)


# --- doctor ---


async def test_doctor_calls_once_and_carries_warnings_as_notes() -> None:
    doctor = Counter(DOCTOR_WARN)
    result = await step_doctor(doctor, redact)
    assert doctor.calls == 1
    assert result.outcome is Outcome.DONE
    notes = result.fields["notes"]
    assert [(n.check_id, n.message_key) for n in notes] == [("permissions", "doctor.permissions.x")]  # type: ignore[attr-defined]
    assert notes[0].fields == {"missing_read": "x=comments"}  # type: ignore[index]


async def test_doctor_clean_report_is_done_without_notes() -> None:
    result = await step_doctor(Counter(DOCTOR_OK), redact)
    assert result.outcome is Outcome.DONE and result.fields["notes"] == ()


async def test_doctor_failures_fail_the_step() -> None:
    result = await step_doctor(Counter(DOCTOR_FAIL), redact)
    assert result.outcome is Outcome.FAILED


async def test_doctor_lock_stops_with_the_same_lock_message() -> None:
    result = await step_doctor(Counter(DOCTOR_LOCKED), redact)
    assert result.outcome is Outcome.FAILED
    assert result.fix_key == "fix.account_locked"
    assert result.fields["locked"] is True and result.fields["minutes"] == 12


async def test_doctor_exception_is_a_redacted_failure_called_once() -> None:
    doctor = Counter(RuntimeError(f"boom {CANARY}"))
    result = await step_doctor(doctor, redact)
    assert doctor.calls == 1 and result.outcome is Outcome.FAILED and CANARY not in repr(result)


# --- the single rule ---


@pytest.mark.parametrize(
    ("verify_result", "doctor_calls"),
    [
        (GOOD, 1),
        (TOKEN_INVALID, 1),
        (NO_PERMISSION, 1),
        (MISSING, 1),
        (RuntimeError("network down"), 1),
        (LOCKED, 0),
    ],
)
async def test_doctor_runs_once_after_any_non_lock_verify(verify_result: object, doctor_calls: int) -> None:
    verify, doctor = Counter(verify_result), Counter(DOCTOR_OK)
    results, locked = await run_network_steps(verify, doctor, redact)
    assert verify.calls == 1
    assert doctor.calls == doctor_calls
    assert locked is (doctor_calls == 0)
    assert [r.step for r in results] == [StepId.VERIFY, StepId.DOCTOR]
    if doctor_calls == 0:
        assert results[1].outcome is Outcome.SKIPPED


async def test_lock_found_by_doctor_also_stops() -> None:
    results, locked = await run_network_steps(Counter(GOOD), Counter(DOCTOR_LOCKED), redact)
    assert locked is True and results[1].fields["locked"] is True


# --- runner hook ---


class FakeInstaller:
    name = "fake"
    platforms = ("darwin",)

    def __init__(self, outcome: InstallOutcome, installed: bool = False) -> None:
        self.outcome = outcome
        self.installed = installed
        self.installs: list[bool] = []

    def available(self, env: object) -> bool:
        return True

    def install(self, plan: RunnerPlan, *, dry_run: bool) -> InstallOutcome:
        self.installs.append(dry_run)
        return self.outcome

    def uninstall(self) -> InstallOutcome:
        return self.outcome

    def status(self) -> InstallProbe:
        return InstallProbe(installed=self.installed, loaded=None, program_exists=False)


def test_runner_default_says_scheduling_comes_later() -> None:
    selected: list[str] = []

    def select(platform: str) -> NoopRunnerInstaller:
        selected.append(platform)
        return NoopRunnerInstaller()

    result = step_runner(FakeEnvironment(), make_choices(), PLAN, select)
    assert selected == ["darwin"]
    assert result.step is StepId.RUNNER and result.outcome is Outcome.SKIPPED
    assert result.message_key == "setup.runner.later"


@pytest.mark.parametrize("dry_run", [False, True])
def test_runner_registered_installer_is_called_once_with_dry_run(dry_run: bool) -> None:
    installer = FakeInstaller(InstallOutcome.INSTALLED)
    result = step_runner(FakeEnvironment(), make_choices(dry_run=dry_run), PLAN, lambda platform: installer)
    assert installer.installs == [dry_run]
    assert result.outcome is Outcome.DONE and result.message_key == "setup.runner.installed"


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (InstallOutcome.ALREADY_INSTALLED, Outcome.UNCHANGED),
        (InstallOutcome.NEEDS_PERSON, Outcome.NEEDS_PERSON),
        (InstallOutcome.FAILED, Outcome.FAILED),
    ],
)
def test_runner_other_outcomes(outcome: InstallOutcome, expected: Outcome) -> None:
    result = step_runner(FakeEnvironment(), make_choices(), PLAN, lambda platform: FakeInstaller(outcome))
    assert result.outcome is expected


# --- no loops, no sleeping, no retries ---


def test_module_has_no_sleep_retry_or_loop() -> None:
    source = (
        Path(__file__).resolve().parent.parent / "src/feedhelm_mcp/setup/core/steps_network.py"
    ).read_text()
    assert re.search(r"sleep|retry|while ", source, re.IGNORECASE) is None


# --- real services against the fake Graph: one request, nothing afterwards ---


async def test_lock_through_the_real_verify_makes_exactly_one_request(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str
) -> None:
    fake_graph.get("/v27.0/debug_token").respond(400, json=error_body(200, 5258005, message="locked"))
    account = fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json={})
    settings = Settings(app_id=APP_ID, ig_user_id=IG_ID)

    async def verify() -> VerifyReport:
        return await run_verify(
            graph_client, settings, app_secret=SecretStr(canary), token_source="env", now=NOW
        )

    doctor = Counter(DOCTOR_OK)
    results, locked = await run_network_steps(verify, doctor, redact)
    assert locked is True
    assert results[0].outcome is Outcome.FAILED and results[0].fix_key == "fix.account_locked"
    assert len(fake_graph.calls) == 1
    assert account.call_count == 0 and doctor.calls == 0


# --- consent ---


def test_runner_asks_once_and_a_yes_installs() -> None:
    installer = FakeInstaller(InstallOutcome.INSTALLED)
    asked: list[int] = []

    def consent() -> bool:
        asked.append(1)
        return True

    result = step_runner(FakeEnvironment(), make_choices(), PLAN, lambda p: installer, consent)
    assert asked == [1] and installer.installs == [False]
    assert result.message_key == "setup.runner.installed"


def test_runner_a_no_is_skipped_and_installs_nothing() -> None:
    installer = FakeInstaller(InstallOutcome.INSTALLED)
    result = step_runner(FakeEnvironment(), make_choices(), PLAN, lambda p: installer, lambda: False)
    assert installer.installs == []
    assert result.outcome is Outcome.SKIPPED and result.message_key == "setup.runner.declined"


def test_runner_yes_defaults_never_makes_a_fresh_install() -> None:
    installer = FakeInstaller(InstallOutcome.INSTALLED, installed=False)

    def never() -> bool:
        raise AssertionError("must not ask")

    choices = make_choices(assume_yes=True)
    result = step_runner(FakeEnvironment(), choices, PLAN, lambda p: installer, never)
    assert installer.installs == []
    assert result.outcome is Outcome.SKIPPED
    assert result.message_key == "setup.runner.not_installed_yes_defaults"


def test_runner_yes_defaults_refreshes_an_existing_install() -> None:
    installer = FakeInstaller(InstallOutcome.ALREADY_INSTALLED, installed=True)
    choices = make_choices(assume_yes=True)
    result = step_runner(FakeEnvironment(), choices, PLAN, lambda p: installer, lambda: False)
    assert installer.installs == [False] and result.outcome is Outcome.UNCHANGED


def test_runner_the_default_installer_is_never_asked_about() -> None:
    def never() -> bool:
        raise AssertionError("must not ask")

    result = step_runner(FakeEnvironment(), make_choices(), PLAN, lambda p: NoopRunnerInstaller(), never)
    assert result.message_key == "setup.runner.later"

"""The setup flow as pure orchestration over ports: local steps, one config write, then the
two network steps, the runner hook and the summary.

Everything outside the process (terminal, files, commands, environment, Meta) enters through
`Ports`; this module imports no subprocess, HTTP or keychain code. Results carry message
keys and small fields; the shell renders them.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.scheduling.model import RUNNER_DIR, RUNNER_LOG_NAME
from feedhelm_mcp.setup.core.autoreply_hook import select_autoreply_enabler
from feedhelm_mcp.setup.core.claude_code import register_claude_code
from feedhelm_mcp.setup.core.config_toml import TomlOutcome, env_shadows, merge_settings
from feedhelm_mcp.setup.core.desktop_install import register_desktop
from feedhelm_mcp.setup.core.locations import claude_skills_dir
from feedhelm_mcp.setup.core.model import Outcome, RegistrationDeps, SetupChoices, StepId, StepResult
from feedhelm_mcp.setup.core.ports import Clock, CommandRunner, Environment, Fs, Prompter
from feedhelm_mcp.setup.core.runner_hook import RunnerPlan, select_runner_installer
from feedhelm_mcp.setup.core.server_entry import ExecutableChoice, entry_for, runner_program
from feedhelm_mcp.setup.core.skill_install import install_skill
from feedhelm_mcp.setup.core.state import SetupState, chosen_settings
from feedhelm_mcp.setup.core.steps_autoreply import SelectEnabler, step_autoreply
from feedhelm_mcp.setup.core.steps_local import (
    step_approval,
    step_capabilities,
    step_credentials_gate,
    step_ids,
    step_language,
    step_prerequisites,
    step_timezone,
)
from feedhelm_mcp.setup.core.steps_media import step_media
from feedhelm_mcp.setup.core.steps_network import (
    DoctorFn,
    SelectInstaller,
    VerifyFn,
    run_network_steps,
    skipped,
    skipped_network_steps,
    step_runner,
)
from feedhelm_mcp.setup.core.summary import SummaryLine, build_summary

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NEEDS_PERSON = 3


@dataclass(frozen=True)
class Ports:
    prompter: Prompter
    fs: Fs
    runner: CommandRunner
    env: Environment
    clock: Clock
    redact: Callable[[str], str]
    skill_files: Mapping[str, bytes]
    state: SetupState
    presence: Callable[[], Mapping[str, bool]]
    environ: Mapping[str, str]
    detected_language: Literal["en", "pt-BR"]
    python_version: tuple[int, int]
    keyring_status: str
    verify_fn: VerifyFn
    doctor_fn: DoctorFn
    select_installer: SelectInstaller = select_runner_installer
    select_autoreply: SelectEnabler = select_autoreply_enabler
    # Presence of the five media storage values by `credentials set` name; None = stage not offered.
    media_presence: Callable[[], Mapping[str, bool]] | None = None


@dataclass(frozen=True)
class RunOutcome:
    results: tuple[StepResult, ...]
    summary: tuple[SummaryLine, ...] = ()
    stop_before_network: bool = False
    stop_all: bool = False
    exit_code: int = EXIT_OK


def exit_code_for(results: tuple[StepResult, ...]) -> int:
    outcomes = {r.outcome for r in results}
    if Outcome.FAILED in outcomes:
        return EXIT_FAILED
    return EXIT_NEEDS_PERSON if Outcome.NEEDS_PERSON in outcomes else EXIT_OK


def _finish(
    ports: Ports, results: list[StepResult], *, stop_before_network: bool, stop_all: bool
) -> RunOutcome:
    done = tuple(results)
    summary = tuple(build_summary(done, ports.state))
    return RunOutcome(done, summary, stop_before_network, stop_all, exit_code_for(done))


def make_runner_plan(choice: ExecutableChoice, platform: str, config_path: Path) -> RunnerPlan:
    """Where the helper's files live (under the state folder, never the config folder) and what it runs."""
    runner_dir = state_dir() / RUNNER_DIR
    return RunnerPlan(
        program=runner_program(choice, platform),
        config_path=config_path,
        state_dir=runner_dir,
        log_path=runner_dir / RUNNER_LOG_NAME,
    )


def _consent(
    ports: Ports, choices: SetupChoices, question_key: str, *, default: bool = True
) -> Callable[[], bool]:
    if choices.assume_yes:
        return lambda: True
    return lambda: ports.prompter.ask_yes_no(question_key, default)


def _register_steps(ports: Ports, choices: SetupChoices, choice: ExecutableChoice) -> list[StepResult]:
    entry = entry_for(choice, ports.env.platform)
    deps = RegistrationDeps(
        ports.fs, ports.runner, ports.env, ports.clock, ports.redact, dry_run=choices.dry_run
    )
    skills_dir = Path(claude_skills_dir(ports.env.home))
    return [
        register_claude_code(deps, entry, _consent(ports, choices, "setup.register.code.replace_question")),
        register_desktop(
            deps,
            entry,
            _consent(ports, choices, "setup.register.desktop.replace_question"),
            _consent(ports, choices, "setup.register.desktop.proceed_question"),
        ),
        install_skill(
            ports.fs,
            ports.clock,
            skills_dir,
            ports.skill_files,
            _consent(ports, choices, "setup.skill.question"),
            choices.dry_run,
        ),
    ]


def _config_result(outcome: Outcome, key: str, fields: Mapping[str, object] | None = None) -> StepResult:
    return StepResult(StepId.CONFIG, outcome, key, fields or {})


def _persist(ports: Ports, choices: SetupChoices, results: list[StepResult]) -> StepResult:
    """One merge, one atomic write, one backup, for every answer of this run together."""
    wanted = chosen_settings(ports.state, results)
    path = ports.state.config_path
    existed = ports.fs.exists(path)
    current = ports.fs.read_bytes(path).decode("utf-8") if existed else ""
    merged = merge_settings(current, wanted)
    shadowed = env_shadows(wanted, ports.environ)
    extra: dict[str, object] = {"path": str(path)}
    if shadowed:
        extra |= {"shadowed": ",".join(shadowed), "shadow_note_key": "setup.config.shadow_note"}
    if merged.outcome is TomlOutcome.UNCHANGED:
        return _config_result(Outcome.UNCHANGED, "setup.config.unchanged", extra)
    if merged.outcome is TomlOutcome.NEEDS_MANUAL:
        return _config_result(
            Outcome.NEEDS_PERSON,
            "setup.config.manual_lines",
            extra | {"lines": "\n".join(merged.lines_to_add)},
        )
    if merged.outcome is TomlOutcome.INVALID_TOML:
        return _config_result(Outcome.NEEDS_PERSON, "setup.config.invalid_file", extra)
    if choices.dry_run:
        return _config_result(Outcome.DONE, "setup.config.saved", extra | {"dry_run": True})
    ports.fs.write_atomic(path, merged.text.encode("utf-8"), backup=existed)
    return _config_result(Outcome.DONE, "setup.config.saved", extra)


def _prerequisites(ports: Ports, choices: SetupChoices, results: list[StepResult]) -> ExecutableChoice | None:
    prereq = step_prerequisites(
        ports.env,
        ports.fs,
        choices,
        python_version=ports.python_version,
        keyring_status=ports.keyring_status,
    )
    results.append(prereq.result)
    return prereq.choice if prereq.result.outcome is Outcome.DONE else None


def _chosen_capabilities(ports: Ports, results: list[StepResult]) -> tuple[str, ...]:
    value = chosen_settings(ports.state, results)["write_capabilities"]
    return tuple(value) if not isinstance(value, str) else ()


def _local_steps(
    ports: Ports, choices: SetupChoices, choice: ExecutableChoice, results: list[StepResult]
) -> bool:
    """Steps 2-8 and the single config write. Returns True when the private keys are missing."""
    results.append(step_language(ports.prompter, choices, ports.state, ports.detected_language))
    results += _register_steps(ports, choices, choice)
    results.append(step_capabilities(ports.prompter, choices, ports.state))
    results.append(step_approval(ports.prompter, choices, ports.state))
    zone = step_timezone(
        ports.prompter, ports.env, choices, ports.state, _chosen_capabilities(ports, results)
    )
    if zone is not None:
        results.append(zone)
    gate = step_credentials_gate(ports.prompter, ports.env, choices, ports.presence)
    results.append(gate)
    blocked = gate.outcome is not Outcome.DONE
    if not blocked:
        results.append(step_ids(ports.prompter, choices, ports.state))
    results.append(_persist(ports, choices, results))
    return blocked


def _runner_step(
    ports: Ports, choices: SetupChoices, plan: RunnerPlan, results: list[StepResult]
) -> StepResult:
    """Offer the scheduled-post helper only when publishing is among the chosen write tools."""
    if "publish" not in _chosen_capabilities(ports, results):
        return skipped(StepId.RUNNER, "setup.runner.not_needed")
    consent = _consent(ports, choices, "setup.runner.question", default=False)
    return step_runner(ports.env, choices, plan, ports.select_installer, consent)


def _autoreply_step(ports: Ports, choices: SetupChoices, results: list[StepResult]) -> StepResult | None:
    """Offer the comment autopilot only when comments is among the chosen tools (after the runner step)."""
    if "comments" not in _chosen_capabilities(ports, results):
        return None
    runner = next((r for r in reversed(results) if r.step is StepId.RUNNER), None)
    return step_autoreply(
        ports.env,
        assume_yes=choices.assume_yes,
        dry_run=choices.dry_run,
        runner_failed=runner is not None and runner.outcome is Outcome.FAILED,
        select=ports.select_autoreply,
        consent=_consent(ports, choices, "setup.autoreply.question", default=False),
    )


def _media_step(ports: Ports, choices: SetupChoices) -> StepResult | None:
    """The optional media storage stage, after the Meta stage; only when the shell supplies presence."""
    if ports.media_presence is None:
        return None
    consent = _consent(ports, choices, "setup.media.question", default=False)
    return step_media(ports.media_presence(), assume_yes=choices.assume_yes, consent=consent)


async def _network(ports: Ports, choices: SetupChoices, blocked: bool, results: list[StepResult]) -> bool:
    """Verify and doctor, once each. Returns True when Meta reported the account lock."""
    if blocked or choices.dry_run:
        key = "setup.network.skipped_no_credentials" if blocked else "setup.network.skipped_dry_run"
        results += skipped_network_steps(key)
        return False
    network, locked = await run_network_steps(ports.verify_fn, ports.doctor_fn, ports.redact)
    results += network
    return locked


async def run_setup(ports: Ports, choices: SetupChoices) -> RunOutcome:
    results: list[StepResult] = []
    choice = _prerequisites(ports, choices, results)
    if choice is None:
        return _finish(ports, results, stop_before_network=True, stop_all=True)
    blocked = _local_steps(ports, choices, choice, results)
    locked = await _network(ports, choices, blocked, results)
    if not locked:
        plan = make_runner_plan(choice, ports.env.platform, ports.state.config_path)
        results.append(_runner_step(ports, choices, plan, results))
        autoreply = _autoreply_step(ports, choices, results)
        if autoreply is not None:
            results.append(autoreply)
        if not blocked and (media := _media_step(ports, choices)) is not None:
            results.append(media)
    return _finish(ports, results, stop_before_network=blocked, stop_all=locked)

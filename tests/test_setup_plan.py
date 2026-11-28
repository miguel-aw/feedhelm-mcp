"""run_setup: 12 ordered steps, single persist, idempotence, resumability, stop before the network."""

import ast
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings, load_settings
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.services.account import VerifyReport, run_verify
from feedhelm_mcp.services.doctor import DoctorReport
from feedhelm_mcp.setup.core.model import Outcome, StepId
from feedhelm_mcp.setup.core.plan import Ports, RunOutcome, run_setup
from feedhelm_mcp.setup.core.ports import CommandResult
from feedhelm_mcp.setup.core.summary import SECTION_ORDER
from tests.fakes.graph_fixtures import error_body
from tests.fakes.setup_fakes import (
    FakeEnvironment,
    FakeFs,
    FakePrompter,
    FixedClock,
    make_choices,
    make_state,
)

HOME = Path("/fake-home")
DESKTOP_DIR = HOME / "Library" / "Application Support" / "Claude"
DESKTOP_CONFIG = DESKTOP_DIR / "claude_desktop_config.json"
CONFIG = HOME / ".config" / "feedhelm" / "config.toml"
PYTHON = "/abs/venv/bin/python"
ENTRY = {"command": PYTHON, "args": ["-m", "feedhelm_mcp", "serve"]}
SKILL = {"SKILL.md": b"# skill\n", "references/a.md": b"a\n"}
BOTH = {"access_token": True, "app_secret": True}
CANARY = "CANARY-SECRET-9f3a"
ORDER = [
    StepId.PREREQUISITES,
    StepId.LANGUAGE,
    StepId.REGISTER_CODE,
    StepId.REGISTER_DESKTOP,
    StepId.INSTALL_SKILL,
    StepId.CAPABILITIES,
    StepId.APPROVAL,
    StepId.TIMEZONE,
    StepId.CREDENTIALS,
    StepId.IDS,
    StepId.CONFIG,
]
FULL_ORDER = [*ORDER, StepId.VERIFY, StepId.DOCTOR, StepId.RUNNER]
GOOD_VERIFY = VerifyReport(ok=True, username="example_account", media_count=3, token_valid=True)
LOCKED_VERIFY = VerifyReport(ok=False, hint_key="fix.account_locked", retry_after_minutes=20)
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


class ScriptedRunner:
    """claude mcp get/add-json/remove by sub-command; remembers what was registered."""

    def __init__(self, registered: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.registered = registered

    def run(self, argv: Sequence[str]) -> CommandResult:
        self.calls.append(list(argv))
        if argv[2] == "get":
            if not self.registered:
                return CommandResult(1, "", "not found")
            return CommandResult(0, f"Command: {PYTHON}\nArgs: -m feedhelm_mcp serve\n", "")
        return CommandResult(0, "", "")

    @property
    def mutations(self) -> list[list[str]]:
        return [c for c in self.calls if c[2] != "get"]


class Service:
    """An async callable returning a fixed report and counting calls."""

    def __init__(self, result: object) -> None:
        self.result = result
        self.calls = 0

    async def __call__(self) -> object:
        self.calls += 1
        return self.result


def by(outcome: RunOutcome, step: StepId):  # type: ignore[no-untyped-def]
    return next(r for r in outcome.results if r.step is step)


def make_ports(
    answers: Sequence[object] = (),
    *,
    fs: FakeFs | None = None,
    runner: ScriptedRunner | None = None,
    env: FakeEnvironment | None = None,
    presence: Mapping[str, bool] = BOTH,
    state_kw: Mapping[str, object] | None = None,
    environ: Mapping[str, str] | None = None,
    detected: str = "pt-BR",
    verify: Service | None = None,
    doctor: Service | None = None,
) -> Ports:
    fs = fs if fs is not None else FakeFs()
    fs.dirs.add(DESKTOP_DIR)
    return Ports(
        prompter=FakePrompter(answers),
        fs=fs,
        runner=runner or ScriptedRunner(),
        env=env or FakeEnvironment(which_table={"claude": "/usr/bin/claude"}),
        clock=FixedClock(),
        redact=lambda text: text.replace(CANARY, "***"),
        skill_files=SKILL,
        state=make_state(**(state_kw or {})),
        presence=lambda: presence,
        environ=environ or {},
        detected_language=detected,  # type: ignore[arg-type]
        python_version=(3, 12),
        keyring_status="available",
        verify_fn=verify or Service(GOOD_VERIFY),  # type: ignore[arg-type]
        doctor_fn=doctor or Service(DoctorReport(checks=[])),  # type: ignore[arg-type]
    )


def happy() -> list[object]:
    # order of prompts: language, desktop proceed, skill, 4 capabilities, approval, time zone, app id, ig id
    return ["pt-BR", True, True, True, False, True, False, "confirm", "Europe/Lisbon", "123456", "987654"]


async def test_happy_path_runs_in_order_and_persists_once() -> None:
    ports = make_ports(happy())
    outcome = await run_setup(ports, make_choices())
    assert [r.step for r in outcome.results] == FULL_ORDER
    assert outcome.stop_all is False and outcome.stop_before_network is False
    fs = ports.fs
    assert isinstance(fs, FakeFs)
    assert fs.writes.count(CONFIG) == 1
    text = fs.files[CONFIG].decode()
    assert 'language = "pt-BR"' in text
    assert 'approval_mode = "confirm"' in text
    assert 'write_capabilities = ["publish", "messages"]' in text
    assert 'app_id = "123456"' in text and 'ig_user_id = "987654"' in text
    assert "token" not in text and "secret" not in text
    assert [r.outcome for r in outcome.results if r.step is StepId.CREDENTIALS] == [Outcome.DONE]


async def test_same_executable_goes_to_both_clients() -> None:
    ports = make_ports(
        happy(), env=FakeEnvironment(which_table={"claude": "/usr/bin/claude", "uvx": "/opt/uvx"})
    )
    await run_setup(ports, make_choices())
    runner = ports.runner
    assert isinstance(runner, ScriptedRunner)
    added = [c for c in runner.calls if c[2] == "add-json"]
    assert json.loads(added[0][4]) == ENTRY
    fs = ports.fs
    assert isinstance(fs, FakeFs)
    assert json.loads(fs.files[DESKTOP_CONFIG])["mcpServers"]["feedhelm"] == ENTRY


async def test_config_with_tables_needs_person_with_exact_lines_and_continues() -> None:
    fs = FakeFs({CONFIG: b"[extra]\nx = 1\n"})
    ports = make_ports(happy(), fs=fs)
    outcome = await run_setup(ports, make_choices())
    config = by(outcome, StepId.CONFIG)
    assert config.outcome is Outcome.NEEDS_PERSON
    assert 'language = "pt-BR"' in str(config.fields["lines"])
    assert fs.files[CONFIG] == b"[extra]\nx = 1\n"
    assert [r.step for r in outcome.results][:10] == ORDER[:10]
    assert [r.step for r in outcome.results][10:] == FULL_ORDER[10:]


async def test_dry_run_writes_and_runs_nothing() -> None:
    ports = make_ports(["pt-BR", False, False, False, False, "auto", "1", "2"])
    outcome = await run_setup(ports, make_choices(dry_run=True))
    fs, runner = ports.fs, ports.runner
    assert isinstance(fs, FakeFs) and isinstance(runner, ScriptedRunner)
    assert fs.writes == [] and fs.files == {}
    assert runner.mutations == []
    config = by(outcome, StepId.CONFIG)
    assert config.fields["dry_run"] is True


def stored_state() -> dict[str, object]:
    return {
        "language": "pt-BR",
        "approval_mode": "confirm",
        "write_capabilities": ("publish", "messages"),
        "app_id": "123456",
        "ig_user_id": "987654",
        "timezone": "Europe/Lisbon",
    }


async def test_second_run_is_unchanged_and_asks_nothing() -> None:
    first = make_ports(happy())
    await run_setup(first, make_choices())
    fs = first.fs
    assert isinstance(fs, FakeFs)
    fs.writes.clear()
    second = make_ports([], fs=fs, runner=ScriptedRunner(registered=True), state_kw=stored_state())
    outcome = await run_setup(second, make_choices(assume_yes=True))
    assert fs.writes == [] and fs.backups == []
    assert isinstance(second.runner, ScriptedRunner) and second.runner.mutations == []
    assert second.prompter.asked == []  # type: ignore[attr-defined]
    allowed = {Outcome.UNCHANGED, Outcome.SKIPPED, Outcome.DONE}
    by_step = {r.step: r.outcome for r in outcome.results}
    assert all(o in allowed for o in by_step.values())
    for step in (StepId.REGISTER_CODE, StepId.REGISTER_DESKTOP, StepId.INSTALL_SKILL, StepId.CONFIG):
        assert by_step[step] is Outcome.UNCHANGED, step
    assert by_step[StepId.IDS] is Outcome.UNCHANGED


async def test_missing_credentials_stop_before_network_and_no_later_step() -> None:
    ports = make_ports(["pt-BR", True, True, False, False, False, False, "auto"], presence={})
    outcome = await run_setup(ports, make_choices())
    assert outcome.stop_before_network is True
    assert outcome.stop_all is False
    assert by(outcome, StepId.CREDENTIALS).outcome is Outcome.NEEDS_PERSON
    assert StepId.IDS not in [r.step for r in outcome.results]
    assert outcome.exit_code == 3
    # what was answered so far is still saved, once
    fs = ports.fs
    assert isinstance(fs, FakeFs)
    assert fs.writes.count(CONFIG) == 1


async def test_failed_prerequisite_stops_everything() -> None:
    ports = make_ports()
    ports = Ports(**{**ports.__dict__, "python_version": (3, 11)})
    outcome = await run_setup(ports, make_choices())
    assert outcome.stop_all is True and outcome.stop_before_network is True
    assert [r.step for r in outcome.results] == [StepId.PREREQUISITES]
    assert outcome.exit_code == 1
    assert isinstance(ports.fs, FakeFs) and ports.fs.writes == []


async def test_no_terminal_without_assume_yes_stops_before_any_write() -> None:
    ports = make_ports(env=FakeEnvironment(is_tty=False))
    outcome = await run_setup(ports, make_choices())
    assert outcome.stop_all is True
    assert outcome.results[0].outcome is Outcome.NEEDS_PERSON
    assert outcome.exit_code == 3
    assert isinstance(ports.fs, FakeFs) and ports.fs.writes == []
    assert isinstance(ports.runner, ScriptedRunner) and ports.runner.calls == []


async def test_env_override_is_reported_as_shadowing() -> None:
    ports = make_ports(happy(), environ={"FEEDHELM_LANGUAGE": "en"})
    outcome = await run_setup(ports, make_choices())
    assert by(outcome, StepId.CONFIG).fields["shadowed"] == "language"


async def test_written_language_round_trips_through_load_settings(tmp_path: Path) -> None:
    ports = make_ports(happy())
    await run_setup(ports, make_choices())
    assert isinstance(ports.fs, FakeFs)
    target = tmp_path / "config.toml"
    target.write_bytes(ports.fs.files[CONFIG])
    loaded = load_settings(config_file=target, env_file=None, overrides={})
    assert loaded.settings.language == "pt-BR"
    assert loaded.settings.approval_mode == "confirm"
    assert loaded.settings.write_capabilities == ["publish", "messages"]
    assert loaded.settings.app_id == "123456"


async def test_canary_never_reaches_any_result_field() -> None:
    ports = make_ports(happy(), presence={"access_token": True, "app_secret": True})
    outcome = await run_setup(ports, make_choices())
    assert CANARY not in repr(outcome)


def test_run_outcome_is_a_dataclass_with_flags() -> None:
    outcome = RunOutcome(results=())
    assert outcome.stop_all is False and outcome.stop_before_network is False and outcome.exit_code == 0


def test_plan_imports_nothing_from_the_outside_world() -> None:
    source = (Path(__file__).resolve().parent.parent / "src/feedhelm_mcp/setup/core/plan.py").read_text()
    banned = {"subprocess", "httpx", "keyring", "os", "sys"}
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported & banned == set()


# --- network steps, runner hook and summary ---


async def test_full_run_calls_verify_and_doctor_once_each_and_summarises() -> None:
    verify, doctor = Service(GOOD_VERIFY), Service(DoctorReport(checks=[]))
    outcome = await run_setup(make_ports(happy(), verify=verify, doctor=doctor), make_choices())
    assert verify.calls == 1 and doctor.calls == 1
    assert by(outcome, StepId.VERIFY).fields == {"username": "example_account", "media_count": 3}
    assert by(outcome, StepId.RUNNER).message_key == "setup.runner.later"
    sections = [line.section_key for line in outcome.summary]
    assert sections == sorted(sections, key=SECTION_ORDER.index)
    assert set(sections) == set(SECTION_ORDER)
    assert outcome.exit_code == 0


async def test_missing_credentials_skip_the_network_but_runner_and_summary_still_run() -> None:
    verify, doctor = Service(GOOD_VERIFY), Service(DoctorReport(checks=[]))
    answers = ["pt-BR", True, True, False, False, False, False, "auto"]
    ports = make_ports(answers, presence={}, verify=verify, doctor=doctor)
    outcome = await run_setup(ports, make_choices())
    assert verify.calls == 0 and doctor.calls == 0
    assert by(outcome, StepId.VERIFY).message_key == "setup.network.skipped_no_credentials"
    assert by(outcome, StepId.DOCTOR).outcome is Outcome.SKIPPED
    assert StepId.RUNNER in [r.step for r in outcome.results]
    assert outcome.summary and outcome.exit_code == 3


async def test_lock_stops_the_run_with_a_non_zero_code_and_one_verify() -> None:
    verify, doctor = Service(LOCKED_VERIFY), Service(DoctorReport(checks=[]))
    outcome = await run_setup(make_ports(happy(), verify=verify, doctor=doctor), make_choices())
    assert outcome.stop_all is True and outcome.exit_code == 1
    assert verify.calls == 1 and doctor.calls == 0
    assert StepId.RUNNER not in [r.step for r in outcome.results]
    next_step = [line for line in outcome.summary if line.section_key == SECTION_ORDER[-1]]
    assert next_step[0].message_key == "setup.verify.locked"
    assert next_step[0].fields["minutes"] == 20


async def test_dry_run_sends_nothing_to_meta() -> None:
    verify, doctor = Service(GOOD_VERIFY), Service(DoctorReport(checks=[]))
    ports = make_ports(["pt-BR", False, False, False, False, "auto", "1", "2"], verify=verify, doctor=doctor)
    outcome = await run_setup(ports, make_choices(dry_run=True))
    assert verify.calls == 0 and doctor.calls == 0
    assert by(outcome, StepId.VERIFY).message_key == "setup.network.skipped_dry_run"


async def test_a_stopped_run_still_has_a_summary() -> None:
    ports = make_ports(env=FakeEnvironment(is_tty=False))
    outcome = await run_setup(ports, make_choices())
    assert outcome.stop_all is True and outcome.summary
    assert outcome.summary[-1].message_key == "setup.prereq.need_terminal"


async def test_repeat_runs_are_unchanged_with_an_identical_summary() -> None:
    fs = FakeFs()
    await run_setup(make_ports(happy(), fs=fs), make_choices())
    summaries = []
    for _ in range(2):
        ports = make_ports([], fs=fs, runner=ScriptedRunner(registered=True), state_kw=stored_state())
        outcome = await run_setup(ports, make_choices(assume_yes=True))
        summaries.append(outcome.summary)
        for result in outcome.results:
            allowed = {Outcome.UNCHANGED, Outcome.SKIPPED}
            if result.step in (StepId.VERIFY, StepId.DOCTOR, StepId.PREREQUISITES, StepId.CREDENTIALS):
                allowed.add(Outcome.DONE)
            assert result.outcome in allowed, result.step
    assert summaries[0] == summaries[1]


async def test_canary_in_presence_and_graph_never_reaches_results_or_summary(
    graph_client: GraphClient, fake_graph: respx.MockRouter, meta_like_canary: str
) -> None:
    fake_graph.get("/v27.0/debug_token").respond(
        400, json=error_body(190, 463, message=f"bad token {meta_like_canary}")
    )
    settings = Settings(app_id="1234567890", ig_user_id=IG_ID)

    async def verify() -> VerifyReport:
        return await run_verify(
            graph_client, settings, app_secret=SecretStr("x"), token_source="env", now=NOW
        )

    ports = make_ports(happy(), presence={"access_token": True, "app_secret": True, meta_like_canary: True})
    ports = Ports(**{**ports.__dict__, "verify_fn": verify})
    outcome = await run_setup(ports, make_choices())
    assert meta_like_canary not in repr(outcome)
    assert by(outcome, StepId.VERIFY).outcome is Outcome.FAILED
    assert len(fake_graph.calls) == 1


async def test_the_runner_plan_has_the_program_the_config_and_state_paths() -> None:
    from dataclasses import replace

    from feedhelm_mcp.config.paths import state_dir
    from feedhelm_mcp.setup.core.runner_hook import InstallOutcome, InstallProbe, RunnerPlan

    seen: list[RunnerPlan] = []

    class Spy:
        name = "spy"
        platforms = ("darwin",)

        def available(self, env: object) -> bool:
            return True

        def install(self, plan: RunnerPlan, *, dry_run: bool) -> InstallOutcome:
            seen.append(plan)
            return InstallOutcome.INSTALLED

        def uninstall(self) -> InstallOutcome:
            return InstallOutcome.INSTALLED

        def status(self) -> InstallProbe:
            return InstallProbe(installed=False, loaded=None, program_exists=False)

    ports = replace(make_ports([*happy(), True]), select_installer=lambda platform: Spy())
    await run_setup(ports, make_choices())
    assert len(seen) == 1
    plan = seen[0]
    assert plan.program == ("/abs/venv/bin/python", "-m", "feedhelm_mcp", "runner", "tick")
    assert plan.config_path == ports.state.config_path
    assert plan.state_dir == state_dir() / "runner"
    assert plan.log_path == state_dir() / "runner" / "runner.log"
    assert ports.state.config_path.parent not in plan.state_dir.parents


class Spy:
    """A real-looking installer (it lists a platform) that counts installs and reports a stored install."""

    name = "spy"
    platforms = ("darwin",)

    def __init__(self, installed: bool = False) -> None:
        self.installed = installed
        self.installs: list[bool] = []

    def available(self, env: object) -> bool:
        return True

    def install(self, plan: object, *, dry_run: bool):  # type: ignore[no-untyped-def]
        from feedhelm_mcp.setup.core.runner_hook import InstallOutcome

        self.installs.append(dry_run)
        return InstallOutcome.INSTALLED

    def uninstall(self):  # type: ignore[no-untyped-def]
        from feedhelm_mcp.setup.core.runner_hook import InstallOutcome

        return InstallOutcome.INSTALLED

    def status(self):  # type: ignore[no-untyped-def]
        from feedhelm_mcp.setup.core.runner_hook import InstallProbe

        return InstallProbe(installed=self.installed, loaded=None, program_exists=False)


async def test_without_publish_the_runner_is_not_offered_and_no_zone_is_asked() -> None:
    from dataclasses import replace

    spy = Spy()
    answers = ["pt-BR", True, True, False, False, False, False, "auto", "1", "2"]
    ports = replace(make_ports(answers), select_installer=lambda platform: spy)
    outcome = await run_setup(ports, make_choices())
    assert spy.installs == []
    assert by(outcome, StepId.RUNNER).message_key == "setup.runner.not_needed"
    assert by(outcome, StepId.RUNNER).outcome is Outcome.SKIPPED
    assert StepId.TIMEZONE not in [r.step for r in outcome.results]
    assert isinstance(ports.prompter, FakePrompter)
    assert "setup.runner.question" not in ports.prompter.asked


async def test_a_yes_installs_once_and_a_no_does_not() -> None:
    from dataclasses import replace

    yes, no = Spy(), Spy()
    ports_yes = replace(make_ports([*happy(), True]), select_installer=lambda platform: yes)
    ports_no = replace(make_ports([*happy(), False]), select_installer=lambda platform: no)
    out_yes = await run_setup(ports_yes, make_choices())
    out_no = await run_setup(ports_no, make_choices())
    assert yes.installs == [False] and no.installs == []
    assert by(out_yes, StepId.RUNNER).message_key == "setup.runner.installed"
    assert by(out_no, StepId.RUNNER).message_key == "setup.runner.declined"
    assert isinstance(ports_yes.prompter, FakePrompter)
    assert ports_yes.prompter.asked.count("setup.runner.question") == 1


async def test_yes_defaults_makes_no_fresh_install_but_refreshes_an_existing_one() -> None:
    from dataclasses import replace

    fresh, existing = Spy(installed=False), Spy(installed=True)
    for spy in (fresh, existing):
        ports = replace(make_ports([], state_kw=stored_state()), select_installer=lambda platform, s=spy: s)  # type: ignore[misc]
        await run_setup(ports, make_choices(assume_yes=True))
    assert fresh.installs == [] and existing.installs == [False]


async def test_the_chosen_time_zone_is_saved_in_the_single_config_write() -> None:
    ports = make_ports(happy())
    await run_setup(ports, make_choices())
    fs = ports.fs
    assert isinstance(fs, FakeFs)
    assert 'timezone = "Europe/Lisbon"' in fs.files[CONFIG].decode()
    assert fs.writes.count(CONFIG) == 1

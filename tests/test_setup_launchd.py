"""LaunchdInstaller against fakes only: file layout, exact launchctl argv, rollback, full removal."""

import plistlib
from pathlib import Path

import pytest

from feedhelm_mcp.setup.adapters.launchd import LAUNCHCTL, LaunchdInstaller
from feedhelm_mcp.setup.core.launchd_plist import LABEL, plist_path, render_plist
from feedhelm_mcp.setup.core.ports import CommandResult
from feedhelm_mcp.setup.core.runner_hook import InstallOutcome, RunnerPlan
from tests.fakes.setup_fakes import FakeCommandRunner, FakeEnvironment, FakeFs

HOME = Path("/Users/example")
STATE = HOME / ".local" / "state" / "feedhelm"
RUNNER = STATE / "runner"
PROGRAM = "/Users/example/bin/feedhelm"
PLAN = RunnerPlan(
    program=(PROGRAM, "runner", "tick"),
    config_path=HOME / ".config" / "feedhelm" / "config.toml",
    state_dir=RUNNER,
    log_path=RUNNER / "runner.log",
)
PLIST = plist_path(HOME)
DOMAIN = "gui/501"
SERVICE = f"{DOMAIN}/{LABEL}"
ENVIRON = {"HOME": str(HOME), "SECRET_TOKEN": "must-not-leak"}


def make(
    results: dict[str, CommandResult] | None = None, files: dict[Path, bytes] | None = None
) -> tuple[LaunchdInstaller, FakeFs, FakeCommandRunner]:
    fs = FakeFs(files)
    runner = FakeCommandRunner(results)
    env = FakeEnvironment(platform="darwin", home=HOME, uid=501)
    return LaunchdInstaller(fs, runner, env, STATE, environ=ENVIRON), fs, runner


def test_identity_and_availability() -> None:
    installer, _, _ = make()
    assert installer.name == "launchd" and installer.platforms == ("darwin",)
    assert installer.available(FakeEnvironment(platform="darwin", uid=501)) is True
    assert installer.available(FakeEnvironment(platform="linux", uid=1000)) is False
    assert installer.available(FakeEnvironment(platform="darwin", uid=None)) is False


def test_dry_run_writes_and_runs_nothing() -> None:
    installer, fs, runner = make()
    assert installer.install(PLAN, dry_run=True) is InstallOutcome.INSTALLED
    assert fs.writes == [] and runner.calls == []


def test_fresh_install_writes_the_plist_and_runs_the_exact_commands() -> None:
    installer, fs, runner = make()
    assert installer.install(PLAN, dry_run=False) is InstallOutcome.INSTALLED
    assert LAUNCHCTL == "/bin/launchctl"
    assert runner.calls == [
        [LAUNCHCTL, "bootout", SERVICE],
        [LAUNCHCTL, "enable", SERVICE],
        [LAUNCHCTL, "bootstrap", DOMAIN, str(PLIST)],
    ]
    data = plistlib.loads(fs.files[PLIST])
    assert data["Label"] == LABEL and data["ProgramArguments"][0] == PROGRAM
    assert "must-not-leak" not in fs.files[PLIST].decode()
    assert PLAN.log_path in fs.files
    assert not any(".bak" in p.name for p in fs.files)
    assert fs.backups == []


class BootoutFails(FakeCommandRunner):
    def run(self, argv):  # type: ignore[no-untyped-def]
        result = super().run(argv)
        return CommandResult(113, "", "not loaded") if argv[1] == "bootout" else result


def test_a_bootout_that_says_not_loaded_does_not_stop_the_install() -> None:
    fs = FakeFs()
    runner = BootoutFails()
    env = FakeEnvironment(platform="darwin", home=HOME, uid=501)
    installer = LaunchdInstaller(fs, runner, env, STATE, environ=ENVIRON)
    assert installer.install(PLAN, dry_run=False) is InstallOutcome.INSTALLED
    assert [c[1] for c in runner.calls] == ["bootout", "enable", "bootstrap"]


def test_identical_plist_already_loaded_is_already_installed() -> None:
    first, fs, _ = make()
    first.install(PLAN, dry_run=False)
    installer, _, runner = make(files=dict(fs.files))
    assert installer.install(PLAN, dry_run=False) is InstallOutcome.ALREADY_INSTALLED
    assert runner.calls == [[LAUNCHCTL, "print", SERVICE]]


class ByVerb(FakeCommandRunner):
    """Scripted results by the launchctl verb (argv[1]); anything else succeeds."""

    def __init__(self, by_verb: dict[str, int]) -> None:
        super().__init__()
        self._by_verb = by_verb

    def run(self, argv):  # type: ignore[no-untyped-def]
        super().run(argv)
        return CommandResult(self._by_verb.get(argv[1], 0), "", "")


def test_identical_plist_but_not_loaded_is_loaded_again() -> None:
    fs = FakeFs({PLIST: render_plist(PLAN, ENVIRON)})
    runner = ByVerb({"print": 113})
    env = FakeEnvironment(platform="darwin", home=HOME, uid=501)
    installer = LaunchdInstaller(fs, runner, env, STATE, environ=ENVIRON)
    assert installer.install(PLAN, dry_run=False) is InstallOutcome.INSTALLED
    assert [LAUNCHCTL, "bootstrap", DOMAIN, str(PLIST)] in runner.calls


def test_a_changed_plist_is_replaced_without_a_backup() -> None:
    old = {PLIST: b"<plist>old</plist>"}
    installer, fs, _ = make(files=old)
    assert installer.install(PLAN, dry_run=False) is InstallOutcome.INSTALLED
    assert fs.files[PLIST] == render_plist(PLAN, ENVIRON)
    assert fs.backups == []


class BootstrapFails(FakeCommandRunner):
    def run(self, argv):  # type: ignore[no-untyped-def]
        result = super().run(argv)
        if argv[1] == "bootstrap":
            return CommandResult(5, "", "Bootstrap failed: 5")
        if argv[1] == "print":
            return CommandResult(113, "", "")
        return result


def test_a_failed_bootstrap_removes_the_plist() -> None:
    fs = FakeFs()
    env = FakeEnvironment(platform="darwin", home=HOME, uid=501)
    installer = LaunchdInstaller(fs, BootstrapFails(), env, STATE, environ=ENVIRON)
    assert installer.install(PLAN, dry_run=False) is InstallOutcome.FAILED
    assert PLIST not in fs.files


def test_a_plan_in_a_protected_folder_fails_without_writing() -> None:
    bad = RunnerPlan(PLAN.program, PLAN.config_path, HOME / "Documents" / "r", HOME / "Documents" / "r" / "l")
    installer, fs, runner = make()
    assert installer.install(bad, dry_run=False) is InstallOutcome.FAILED
    assert fs.writes == [] and runner.calls == []


def test_uninstall_removes_the_plist_and_the_runner_folder_only() -> None:
    files = {
        PLIST: b"x",
        RUNNER / "runner.log": b"log",
        RUNNER / "tick.lock": b"",
        RUNNER / "spool" / "a.mp4": b"v",
        STATE / "safety.db": b"db",
        STATE / "audit.log": b"audit",
    }
    installer, fs, runner = make(files=files)
    assert installer.uninstall() is InstallOutcome.INSTALLED
    assert [LAUNCHCTL, "bootout", SERVICE] in runner.calls
    assert PLIST not in fs.files
    assert not any(RUNNER in p.parents for p in fs.files)
    assert STATE / "safety.db" in fs.files and STATE / "audit.log" in fs.files


def test_uninstall_ignores_a_bootout_that_says_not_loaded() -> None:
    installer, fs, _ = make({LAUNCHCTL: CommandResult(113, "", "")}, {PLIST: b"x"})
    assert installer.uninstall() is InstallOutcome.INSTALLED
    assert PLIST not in fs.files


def test_uninstall_when_nothing_is_there_still_succeeds() -> None:
    installer, _, _ = make()
    assert installer.uninstall() is InstallOutcome.INSTALLED


def test_a_failing_remove_is_a_failed_uninstall() -> None:
    class BrokenFs(FakeFs):
        def remove(self, path: Path) -> bool:
            raise OSError("denied")

    fs = BrokenFs({PLIST: b"x"})
    env = FakeEnvironment(platform="darwin", home=HOME, uid=501)
    installer = LaunchdInstaller(fs, FakeCommandRunner(), env, STATE, environ=ENVIRON)
    assert installer.uninstall() is InstallOutcome.FAILED


def test_status_reads_files_and_exit_codes_only() -> None:
    installer, _fs, runner = make()
    probe = installer.status()
    assert (probe.installed, probe.loaded, probe.program_exists) == (False, False, False)
    assert runner.calls == []
    files = {PLIST: render_plist(PLAN, ENVIRON), Path(PROGRAM): b"bin"}
    loaded, _, _ = make(files=files)
    probe = loaded.status()
    assert (probe.installed, probe.loaded, probe.program_exists) == (True, True, True)


@pytest.mark.parametrize(("code", "expected"), [(0, True), (113, False), (127, None)])
def test_status_loaded_follows_the_print_exit_code(code: int, expected: bool | None) -> None:
    installer, _, _ = make({LAUNCHCTL: CommandResult(code, "", "")}, {PLIST: render_plist(PLAN, ENVIRON)})
    assert installer.status().loaded is expected


def test_status_with_a_broken_plist_does_not_crash() -> None:
    installer, _, _ = make(files={PLIST: b"not a plist"})
    probe = installer.status()
    assert probe.installed is True and probe.program_exists is False

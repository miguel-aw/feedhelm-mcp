"""`runner install | uninstall`: one question, fake launchctl only, nothing left behind."""

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.cli import runner as cli_runner
from feedhelm_mcp.cli import setup as cli_setup
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling.model import NewSchedule, RunnerKey, ScheduleState
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.setup.adapters.fs import RealFs
from tests.fakes.setup_fakes import FakeCommandRunner, FakeEnvironment, FixedClock

LABEL = "local.feedhelm.runner"


@pytest.fixture
def home() -> Path:
    return Path(os.environ["HOME"])


@pytest.fixture
def commands() -> FakeCommandRunner:
    return FakeCommandRunner()


@pytest.fixture
def adapters(monkeypatch: pytest.MonkeyPatch, home: Path, commands: FakeCommandRunner) -> Callable[..., None]:
    def _use(platform: str = "darwin") -> None:
        env = FakeEnvironment(platform=platform, home=home, which_table={"feedhelm": "/abs/bin/feedhelm"})
        built = cli_setup.Adapters(
            fs=RealFs(FixedClock()), runner=commands, env=env, clock=FixedClock(), input_fn=input
        )
        monkeypatch.setattr(cli_setup, "ADAPTERS", lambda: built)

    return _use


@pytest.fixture(autouse=True)
def _no_terminal(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(cli_runner, "_stdin_isatty", lambda: False)
    yield


def _plist(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _store() -> ScheduleStore:
    return ScheduleStore(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock())


def _queue(n: int) -> ScheduleStore:
    store = _store()
    for i in range(n):
        store.insert(
            NewSchedule(
                replay_tool="publish_image",
                kind="image",
                args={"a": i},
                payload_hash=f"h{i}",
                request_key=f"r{i}",
                scheduled_at=SystemWallClock().now().timestamp() + 3600 + i,
                display_tz="UTC",
                ig_user_id="1",
            )
        )
    return store


def _args(*argv: str) -> object:
    return cli_main.build_parser().parse_args(["runner", *argv])


def _asking(answer: str, seen: list[str] | None = None) -> Callable[[str], str]:
    def ask(prompt: str) -> str:
        if seen is not None:
            seen.append(prompt)
        return answer

    return ask


def test_the_parser_knows_install_and_uninstall() -> None:
    assert _args("install", "--yes").runner_action == "install"  # type: ignore[attr-defined]
    assert _args("uninstall", "--yes").runner_action == "uninstall"  # type: ignore[attr-defined]


def test_install_with_yes_installs_and_speaks_plainly(
    adapters: Callable[..., None], commands: FakeCommandRunner, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    assert cli_main.main(["runner", "install", "--yes", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert _plist(home).is_file()
    assert [c[1] for c in commands.calls] == ["bootout", "enable", "bootstrap"]
    assert t("setup.runner.installed", "en") in out


def test_install_asks_once_and_a_yes_installs(
    adapters: Callable[..., None], commands: FakeCommandRunner, home: Path
) -> None:
    adapters()
    seen: list[str] = []
    args = _args("install", "--lang", "en")
    code = cli_runner.cmd_runner_install(args, Redactor(), is_tty=lambda: True, ask=_asking("y", seen))  # type: ignore[arg-type]
    assert code == 0 and len(seen) == 1
    assert t("setup.runner.question", "en") in seen[0]
    assert _plist(home).is_file()


def test_install_a_no_changes_nothing(
    adapters: Callable[..., None], commands: FakeCommandRunner, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    args = _args("install", "--lang", "en")
    code = cli_runner.cmd_runner_install(args, Redactor(), is_tty=lambda: True, ask=_asking("n"))  # type: ignore[arg-type]
    assert code == 0
    assert not _plist(home).exists() and commands.calls == []
    assert t("setup.runner.declined", "en") in capsys.readouterr().out


def test_install_without_a_terminal_and_without_yes_refuses(
    adapters: Callable[..., None], commands: FakeCommandRunner, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    assert cli_main.main(["runner", "install", "--lang", "en"]) == 1
    assert t("sched.install.needs_terminal", "en") in capsys.readouterr().err
    assert not _plist(home).exists() and commands.calls == []


def test_install_on_another_system_says_so_and_exits_zero(
    adapters: Callable[..., None], commands: FakeCommandRunner, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters("linux")
    assert cli_main.main(["runner", "install", "--yes", "--lang", "en"]) == 0
    assert t("sched.runner_not_available_here", "en") in capsys.readouterr().out
    assert commands.calls == []


def test_install_twice_is_already_installed(
    adapters: Callable[..., None], commands: FakeCommandRunner, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    capsys.readouterr()
    assert cli_main.main(["runner", "install", "--yes", "--lang", "en"]) == 0
    assert t("setup.runner.unchanged", "en") in capsys.readouterr().out


def test_uninstall_with_nothing_queued_asks_nothing_and_removes_everything(
    adapters: Callable[..., None], commands: FakeCommandRunner, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    runner_dir = state_dir() / "runner"
    assert runner_dir.is_dir()
    capsys.readouterr()
    code = cli_main.main(["runner", "uninstall", "--lang", "en"])
    assert code == 0
    assert not _plist(home).exists() and not runner_dir.exists()
    assert ["/bin/launchctl", "bootout"] == commands.calls[-1][:2]
    assert t("sched.uninstall.done", "en") in capsys.readouterr().out


def test_uninstall_names_the_queued_count_and_a_yes_cancels_them(
    adapters: Callable[..., None], home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    store = _queue(2)
    store.runner_set(RunnerKey.LAST_TICK_AT, "1")
    seen: list[str] = []
    args = _args("uninstall", "--lang", "en")
    code = cli_runner.cmd_runner_uninstall(args, Redactor(), is_tty=lambda: True, ask=_asking("y", seen))  # type: ignore[arg-type]
    assert code == 0
    assert seen == [t("sched.uninstall.question", "en", count=2)]
    after = _store()
    assert after.list_items() == []
    cancelled = [i for i in after.list_items(include_done=True) if i.state is ScheduleState.CANCELLED]
    assert len(cancelled) == 2
    assert {i.error_key for i in cancelled} == {"sched.cancelled_runner_removed"}
    assert after.runner_get(RunnerKey.LAST_TICK_AT) is None
    assert not _plist(home).exists()
    assert (state_dir() / SAFETY_DB_NAME).exists()
    assert t("sched.uninstall.done", "en") in capsys.readouterr().out


def test_uninstall_a_no_changes_nothing(adapters: Callable[..., None], home: Path) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    _queue(1)
    args = _args("uninstall", "--lang", "en")
    code = cli_runner.cmd_runner_uninstall(args, Redactor(), is_tty=lambda: True, ask=_asking("n"))  # type: ignore[arg-type]
    assert code == 0
    assert _plist(home).is_file() and len(_store().list_items()) == 1


def test_uninstall_with_queued_items_and_no_terminal_refuses_without_yes(
    adapters: Callable[..., None], home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    _queue(1)
    assert cli_main.main(["runner", "uninstall", "--lang", "en"]) == 1
    assert _plist(home).is_file() and len(_store().list_items()) == 1
    assert t("sched.install.needs_terminal", "en") in capsys.readouterr().err


def test_uninstall_keeps_the_audit_log_and_publish_history(adapters: Callable[..., None], home: Path) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    keep = state_dir() / "audit.jsonl"
    keep.write_text("{}\n")
    assert cli_main.main(["runner", "uninstall", "--lang", "en"]) == 0
    assert keep.read_text() == "{}\n"
    assert not [p for p in (home / "Library" / "LaunchAgents").iterdir()]


def test_uninstall_on_another_system_says_so(
    adapters: Callable[..., None], commands: FakeCommandRunner, capsys: pytest.CaptureFixture[str]
) -> None:
    adapters("linux")
    assert cli_main.main(["runner", "uninstall", "--lang", "en"]) == 0
    assert t("sched.runner_not_available_here", "en") in capsys.readouterr().out
    assert commands.calls == []


def test_the_commands_are_listed_in_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli_main.build_parser().parse_args(["runner", "--help"])
    out = capsys.readouterr().out
    assert "install" in out and "uninstall" in out

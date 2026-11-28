"""`runner tick | status | resume`: quiet, safe, plain words. No real launchd, network or state dir."""

import os
import stat
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.cli import runner as cli_runner
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.runner.logfile import cap_log
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.process_lock import try_lock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling.model import NewSchedule, RunnerKey
from feedhelm_mcp.scheduling.store import ScheduleStore


def _store() -> ScheduleStore:
    return ScheduleStore(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock())


def _args(*argv: str) -> object:
    return cli_main.build_parser().parse_args(["runner", *argv])


def test_tick_with_no_work_is_quiet_makes_no_request_and_beats(
    capsys: pytest.CaptureFixture[str], fake_graph: respx.MockRouter
) -> None:
    assert cli_main.main(["runner", "tick"]) == 0
    assert capsys.readouterr().out == ""
    assert not fake_graph.calls
    assert _store().runner_get(RunnerKey.LAST_TICK_AT) is not None


def test_tick_when_busy_exits_zero_and_does_nothing(
    capsys: pytest.CaptureFixture[str], fake_graph: respx.MockRouter
) -> None:
    held = try_lock(state_dir() / "runner" / "tick.lock")
    assert held is not None
    try:
        assert cli_main.main(["runner", "tick"]) == 0
    finally:
        held.release()
    assert capsys.readouterr().out == "" and not fake_graph.calls
    assert not (state_dir() / SAFETY_DB_NAME).exists() or _store().runner_get(RunnerKey.LAST_TICK_AT) is None


def test_tick_with_a_bad_config_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text('approval_mode = "bogus"\n')
    assert cli_main.main(["runner", "tick", "--config", str(bad)]) == 2
    assert capsys.readouterr().out == ""


def test_tick_caps_and_creates_a_private_log(capsys: pytest.CaptureFixture[str]) -> None:
    log = state_dir() / "runner" / "runner.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"x" * 200_000)
    cfg = state_dir().parent / "cap.toml"
    cfg.write_text("runner_log_max_bytes = 65536\n")
    assert cli_main.main(["runner", "tick", "--config", str(cfg)]) == 0
    assert log.stat().st_size == 0 and stat.S_IMODE(log.stat().st_mode) == 0o600
    assert (log.parent / "runner.log.1").stat().st_size == 200_000


def test_cap_log_keeps_a_small_file_and_replaces_the_old_backup(tmp_path: Path) -> None:
    log = tmp_path / "run" / "runner.log"
    cap_log(log, 100)
    assert log.exists() and stat.S_IMODE(log.stat().st_mode) == 0o600
    log.write_bytes(b"a" * 50)
    cap_log(log, 100)
    assert log.read_bytes() == b"a" * 50 and not (tmp_path / "run" / "runner.log.1").exists()
    log.write_bytes(b"b" * 150)
    (tmp_path / "run" / "runner.log.1").write_bytes(b"old")
    cap_log(log, 100)
    assert (tmp_path / "run" / "runner.log.1").read_bytes() == b"b" * 150 and log.stat().st_size == 0
    assert stat.S_IMODE((tmp_path / "run" / "runner.log.1").stat().st_mode) == 0o600


def test_cap_log_refuses_to_follow_a_symlink(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.txt"
    target.write_text("keep")
    log = tmp_path / "runner.log"
    os.symlink(target, log)
    with pytest.raises(OSError):
        cap_log(log, 10)
    assert target.read_text() == "keep"


def test_status_in_plain_words(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_runner, "PLATFORM", "darwin")
    assert cli_main.main(["runner", "status", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert t("sched.runner_not_installed", "en") in out
    assert "Waiting: 0" in out


def test_status_shows_halt_and_counts(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_runner, "PLATFORM", "darwin")
    plist = Path.home() / "Library" / "LaunchAgents" / "local.feedhelm.runner.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(b"x")
    store = _store()
    store.insert(
        NewSchedule(
            replay_tool="publish_image",
            kind="image",
            args={"a": 1},
            payload_hash="h",
            request_key="r1",
            scheduled_at=SystemWallClock().now().timestamp() + 3600,
            display_tz="UTC",
            ig_user_id="1",
        )
    )
    store.runner_set(RunnerKey.HALTED_REASON, "account_locked")
    assert cli_main.main(["runner", "status", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert t("sched.runner_halted", "en") in out and "Waiting: 1" in out


def test_status_on_another_platform_says_so(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_runner, "PLATFORM", "linux")
    assert cli_main.main(["runner", "status", "--lang", "en"]) == 0
    assert t("sched.runner_not_available_here", "en") in capsys.readouterr().out


def test_resume_when_not_halted_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["runner", "resume", "--yes", "--lang", "en"]) == 0
    assert t("sched.runner_not_halted", "en") in capsys.readouterr().out


def _halted() -> ScheduleStore:
    store = _store()
    store.runner_set(RunnerKey.HALTED_REASON, "account_locked")
    store.runner_set(RunnerKey.BLOCKED_UNTIL, "9999999999")
    store.runner_set(RunnerKey.BLOCKED_REASON, "cap")
    return store


def test_resume_shows_the_fix_then_clears_the_halt_on_yes(capsys: pytest.CaptureFixture[str]) -> None:
    store = _halted()
    args = _args("resume", "--lang", "en")
    code = cli_runner.cmd_runner_resume(args, Redactor(), is_tty=lambda: True, ask=lambda _: "yes")  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert code == 0 and "Confirm account" in out and t("sched.resume.done", "en") in out
    assert store.runner_get(RunnerKey.HALTED_REASON) is None
    assert store.runner_get(RunnerKey.BLOCKED_UNTIL) is None


def test_resume_on_no_changes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    store = _halted()
    args = _args("resume", "--lang", "en")
    code = cli_runner.cmd_runner_resume(args, Redactor(), is_tty=lambda: True, ask=lambda _: "no")  # type: ignore[arg-type]
    assert code == 1 and t("sched.resume.declined", "en") in capsys.readouterr().err
    assert store.runner_get(RunnerKey.HALTED_REASON) == "account_locked"


def test_resume_without_a_terminal_refuses_unless_yes(capsys: pytest.CaptureFixture[str]) -> None:
    store = _halted()
    args = _args("resume", "--lang", "en")
    code = cli_runner.cmd_runner_resume(args, Redactor(), is_tty=lambda: False, ask=lambda _: "yes")  # type: ignore[arg-type]
    assert code == 1 and t("sched.resume.needs_terminal", "en") in capsys.readouterr().err
    assert store.runner_get(RunnerKey.HALTED_REASON) == "account_locked"
    flagged = _args("resume", "--yes", "--lang", "en")
    assert cli_runner.cmd_runner_resume(flagged, Redactor(), is_tty=lambda: False) == 0  # type: ignore[arg-type]
    assert store.runner_get(RunnerKey.HALTED_REASON) is None


def test_status_shows_the_last_check_in_the_person_zone(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli_runner, "PLATFORM", "darwin")
    cfg = tmp_path / "zone.toml"
    cfg.write_text('timezone = "America/New_York"\n')
    _store().runner_set(RunnerKey.LAST_TICK_AT, "1795176000")  # 2026-11-20T12:00:00Z
    assert cli_main.main(["runner", "status", "--lang", "en", "--config", str(cfg)]) == 0
    assert "Friday, November 20, 07:00 (America/New_York)" in capsys.readouterr().out

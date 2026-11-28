"""Real adapters behind the setup ports: atomic fs, single subprocess runner, terminal prompter."""

import logging
import os
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp.cli.prompt import PromptUnavailable
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.setup.adapters import command_runner as runner_module
from feedhelm_mcp.setup.adapters import fs as fs_module
from feedhelm_mcp.setup.adapters.command_runner import SubprocessRunner
from feedhelm_mcp.setup.adapters.fs import RealFs, UnsafePath
from feedhelm_mcp.setup.adapters.prompter import PromptGaveUp, TtyPrompter
from feedhelm_mcp.setup.core.ports import CommandResult, Fs


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 20, 12, 30, 45, tzinfo=UTC)


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


@pytest.fixture
def fs() -> Fs:
    return RealFs(FixedClock())


def test_write_new_file_is_private_and_has_no_backup(work: Path, fs: Fs) -> None:
    target = work / "Claude" / "cfg.json"
    assert fs.write_atomic(target, b"{}\n", backup=True) is None
    assert target.read_bytes() == b"{}\n"
    assert mode(target) == 0o600
    assert sorted(p.name for p in target.parent.iterdir()) == ["cfg.json"]


def test_existing_file_gets_timestamped_private_backup(work: Path, fs: Fs) -> None:
    target = work / "cfg.json"
    target.write_bytes(b"old")
    target.chmod(0o644)
    backup = fs.write_atomic(target, b"new", backup=True)
    assert backup == work / "cfg.json.bak-20261120T123045Z"
    assert backup.read_bytes() == b"old"
    assert mode(backup) == 0o600
    assert target.read_bytes() == b"new"


def test_existing_mode_is_preserved(work: Path, fs: Fs) -> None:
    target = work / "cfg.json"
    target.write_bytes(b"old")
    target.chmod(0o640)
    fs.write_atomic(target, b"new", backup=False)
    assert mode(target) == 0o640
    assert sorted(p.name for p in work.iterdir()) == ["cfg.json"]


def test_backup_false_makes_no_backup(work: Path, fs: Fs) -> None:
    target = work / "cfg.json"
    target.write_bytes(b"old")
    assert fs.write_atomic(target, b"new", backup=False) is None
    assert [p.name for p in work.iterdir()] == ["cfg.json"]


def test_failure_before_replace_leaves_original_and_no_temp(
    work: Path, fs: Fs, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = work / "cfg.json"
    target.write_bytes(b"original")

    def boom(*_: object, **__: object) -> None:
        raise OSError("simulated crash")

    monkeypatch.setattr(fs_module.os, "replace", boom)
    with pytest.raises(OSError, match="simulated"):
        fs.write_atomic(target, b"new", backup=False)
    assert target.read_bytes() == b"original"
    assert [p.name for p in work.iterdir()] == ["cfg.json"]


def test_symlinked_parent_is_refused(work: Path, fs: Fs) -> None:
    real = work / "real"
    real.mkdir()
    link = work / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(UnsafePath):
        fs.write_atomic(link / "cfg.json", b"x", backup=False)
    assert list(real.iterdir()) == []


def test_symlinked_target_is_refused(work: Path, fs: Fs) -> None:
    outside = work / "outside.txt"
    outside.write_bytes(b"keep")
    target = work / "cfg.json"
    target.symlink_to(outside)
    with pytest.raises(UnsafePath):
        fs.write_atomic(target, b"x", backup=False)
    assert outside.read_bytes() == b"keep"


def test_reads_and_listing(work: Path, fs: Fs) -> None:
    (work / "b.txt").write_bytes(b"b")
    (work / "a.txt").write_bytes(b"a")
    assert fs.list_dir(work) == ["a.txt", "b.txt"]
    assert fs.read_bytes(work / "a.txt") == b"a"
    assert fs.exists(work / "a.txt") and not fs.exists(work / "zzz")
    assert fs.mode_of(work / "zzz") is None
    (work / "a.txt").chmod(0o640)
    assert fs.mode_of(work / "a.txt") == 0o640
    with pytest.raises(FileNotFoundError):
        fs.read_bytes(work / "missing")


def test_umask_cannot_loosen_new_file_mode(work: Path, fs: Fs) -> None:
    old = os.umask(0)
    try:
        fs.write_atomic(work / "cfg.json", b"x", backup=False)
    finally:
        os.umask(old)
    assert mode(work / "cfg.json") == 0o600


# --- command runner ------------------------------------------------------------------

PKG = Path(runner_module.__file__).resolve().parent.parent


def test_runner_runs_a_harmless_local_command() -> None:
    result = SubprocessRunner().run([sys.executable, "-c", "print('ok')"])
    assert result == CommandResult(0, "ok\n", "")


def test_runner_rejects_a_string_argv() -> None:
    with pytest.raises(TypeError):
        SubprocessRunner().run("echo hi")  # type: ignore[arg-type]


def test_runner_never_uses_a_shell_and_sets_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(argv: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["argv"] = argv
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "out", "err")

    monkeypatch.setattr(runner_module.subprocess, "run", fake_run)
    result = SubprocessRunner(timeout_seconds=7).run(["prog", "a b", "--x"])
    assert result == CommandResult(0, "out", "err")
    assert seen["argv"] == ["prog", "a b", "--x"]
    assert seen.get("shell") is not True
    assert seen["check"] is False and seen["text"] is True
    assert seen["timeout"] == 7
    assert seen["stdin"] == subprocess.DEVNULL


def test_runner_timeout_and_missing_program_do_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(argv: Any, **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(runner_module.subprocess, "run", slow)
    assert SubprocessRunner().run(["prog"]) == CommandResult(124, "", "timeout")
    monkeypatch.undo()
    missing = SubprocessRunner().run(["/no/such/program-xyz"])
    assert missing.returncode == 127


def test_runner_logs_only_the_program_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, canary: str
) -> None:
    monkeypatch.setattr(
        runner_module.subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0, "", "")
    )
    with caplog.at_level(logging.DEBUG):
        SubprocessRunner().run(["prog", canary])
    assert canary not in caplog.text


def test_subprocess_is_imported_only_by_the_runner_adapter() -> None:
    importers = [p.name for p in (PKG).rglob("*.py") if "import subprocess" in p.read_text(encoding="utf-8")]
    assert importers == ["command_runner.py"]


# --- prompter ------------------------------------------------------------------------


def make_prompter(answers: list[str], lang: str = "en") -> tuple[TtyPrompter, list[str], list[str]]:
    queue = list(answers)
    shown: list[str] = []
    asked: list[str] = []

    def input_fn(prompt: str) -> str:
        asked.append(prompt)
        if not queue:
            raise EOFError
        return queue.pop(0)

    return TtyPrompter(lang, input_fn, shown.append), shown, asked  # type: ignore[arg-type]


@pytest.mark.parametrize("answer", ["y", "Y", "yes", "s", "sim", "SIM"])
def test_yes_variants(answer: str) -> None:
    prompter, _, _ = make_prompter([answer])
    assert prompter.ask_yes_no("setup.q", default=False) is True


@pytest.mark.parametrize("answer", ["n", "no", "nao", "não", "NAO"])
def test_no_variants(answer: str) -> None:
    prompter, _, _ = make_prompter([answer])
    assert prompter.ask_yes_no("setup.q", default=True) is False


def test_empty_answer_returns_default() -> None:
    assert make_prompter([""])[0].ask_yes_no("setup.q", default=True) is True
    assert make_prompter(["  "])[0].ask_yes_no("setup.q", default=False) is False


def test_yes_no_reasks_at_most_three_times_then_default() -> None:
    prompter, shown, asked = make_prompter(["x", "y?", "maybe", "yes"])
    assert prompter.ask_yes_no("setup.q", default=False) is False
    assert len(asked) == 3
    assert shown.count(t("setup.prompt.invalid", "en")) == 3


def test_question_text_comes_from_the_catalog_in_the_chosen_language() -> None:
    prompter, shown, asked = make_prompter(["s"], lang="pt-BR")
    prompter.ask_yes_no("setup.prompt.invalid", default=True)
    assert t("setup.prompt.invalid", "pt-BR") in "".join(shown + asked)
    assert "[S/n]" in "".join(shown + asked)


def test_choice_by_number_or_exact_name() -> None:
    options = ["auto", "confirm"]
    assert make_prompter(["2"])[0].ask_choice("setup.q", options, "auto") == "confirm"
    assert make_prompter(["auto"])[0].ask_choice("setup.q", options, "confirm") == "auto"
    assert make_prompter([""])[0].ask_choice("setup.q", options, "confirm") == "confirm"


def test_choice_lists_options_numbered_and_gives_up_to_default() -> None:
    prompter, shown, _ = make_prompter(["7", "zzz", "0"])
    assert prompter.ask_choice("setup.q", ["auto", "confirm"], "auto") == "auto"
    text = "\n".join(shown)
    assert "1) auto" in text and "2) confirm" in text


def test_text_validates_with_regex_and_gives_up() -> None:
    assert make_prompter(["123"])[0].ask_text("setup.q", r"\d+", "") == "123"
    assert make_prompter(["  456 "])[0].ask_text("setup.q", r"\d+", "") == "456"
    assert make_prompter([""])[0].ask_text("setup.q", r"\d+", "99") == "99"
    with pytest.raises(PromptGaveUp):
        make_prompter(["a", "b", "c"])[0].ask_text("setup.q", r"\d+", "")


def test_bilingual_choice_shows_both_languages_pt_first() -> None:
    prompter, shown, asked = make_prompter(["1"], lang="en")
    choice = prompter.ask_choice_bilingual("setup.prompt.invalid", ["pt-BR", "en"], "pt-BR")
    assert choice == "pt-BR"
    text = "\n".join(shown + asked)
    pt, en = t("setup.prompt.invalid", "pt-BR"), t("setup.prompt.invalid", "en")
    assert pt in text and en in text and text.index(pt) < text.index(en)


def test_eof_means_prompt_unavailable_never_a_loop() -> None:
    for call in (
        lambda p: p.ask_yes_no("setup.q", True),
        lambda p: p.ask_choice("setup.q", ["a", "b"], "a"),
        lambda p: p.ask_text("setup.q", ".+", "x"),
        lambda p: p.wait_enter("setup.q"),
    ):
        prompter, _, _ = make_prompter([])
        with pytest.raises(PromptUnavailable):
            call(prompter)


def test_say_prints_the_message_with_fields_and_asks_nothing() -> None:
    prompter, shown, asked = make_prompter([], lang="pt-BR")
    prompter.say("setup.ids.gave_up", which="app_id")
    assert shown == [t("setup.ids.gave_up", "pt-BR", which="app_id")]
    assert asked == []


def test_set_language_changes_the_following_messages() -> None:
    prompter, shown, _ = make_prompter([], lang="en")
    prompter.set_language("pt-BR")
    prompter.say("setup.ids.invalid")
    assert shown == [t("setup.ids.invalid", "pt-BR")]
    prompter.set_language("xx")  # unknown languages are ignored
    prompter.say("setup.ids.invalid")
    assert shown[-1] == t("setup.ids.invalid", "pt-BR")


def test_wait_enter_returns_after_a_line() -> None:
    prompter, _, asked = make_prompter([""])
    prompter.wait_enter("setup.q")
    assert len(asked) == 1


def test_prompter_has_no_secret_path() -> None:
    source = (PKG / "adapters" / "prompter.py").read_text(encoding="utf-8")
    assert "getpass" not in source and "hidden_prompt" not in source


# -- removal ports (installer / uninstaller) ---------------------------------------------------


def test_remove_deletes_a_regular_file_and_reports_absent(work: Path, fs: Fs) -> None:
    target = work / "agent.plist"
    target.write_bytes(b"x")
    assert fs.remove(target) is True
    assert not target.exists()
    assert fs.remove(target) is False


def test_remove_refuses_a_symlink_and_a_directory(work: Path, fs: Fs) -> None:
    outside = work / "outside.txt"
    outside.write_bytes(b"keep")
    link = work / "link"
    link.symlink_to(outside)
    with pytest.raises(UnsafePath):
        fs.remove(link)
    folder = work / "folder"
    folder.mkdir()
    with pytest.raises(UnsafePath):
        fs.remove(folder)
    assert outside.read_bytes() == b"keep" and folder.is_dir()


def test_remove_tree_removes_only_inside_the_given_root(work: Path, fs: Fs) -> None:
    root = work / "state"
    target = root / "runner"
    (target / "spool").mkdir(parents=True)
    (target / "spool" / "a.mp4").write_bytes(b"v")
    (root / "safety.db").write_bytes(b"db")
    assert fs.remove_tree(target, inside=root) is True
    assert not target.exists() and (root / "safety.db").exists()
    assert fs.remove_tree(target, inside=root) is False


def test_remove_tree_refuses_outside_paths_the_root_itself_and_symlinks(work: Path, fs: Fs) -> None:
    root = work / "state"
    root.mkdir()
    elsewhere = work / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_bytes(b"keep")
    with pytest.raises(UnsafePath):
        fs.remove_tree(elsewhere, inside=root)
    with pytest.raises(UnsafePath):
        fs.remove_tree(root, inside=root)
    link = root / "runner"
    link.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(UnsafePath):
        fs.remove_tree(link, inside=root)
    assert (elsewhere / "keep.txt").read_bytes() == b"keep"


def test_remove_tree_refuses_dotdot_escapes(work: Path, fs: Fs) -> None:
    root = work / "state"
    root.mkdir()
    sibling = work / "sibling"
    sibling.mkdir()
    with pytest.raises(UnsafePath):
        fs.remove_tree(root / ".." / "sibling", inside=root)
    assert sibling.is_dir()


# -- environment: user id and the system time zone link ---------------------------------------


def test_real_environment_knows_the_user_id_and_the_localtime_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from feedhelm_mcp.setup.adapters import environment as env_module
    from feedhelm_mcp.setup.adapters.environment import RealEnvironment

    env = RealEnvironment()
    assert env.uid == (os.getuid() if sys.platform != "win32" else None)
    zone = tmp_path / "zoneinfo" / "Europe" / "Lisbon"
    zone.parent.mkdir(parents=True)
    zone.write_bytes(b"tz")
    link = tmp_path / "localtime"
    link.symlink_to(zone)
    monkeypatch.setattr(env_module, "LOCALTIME_LINK", str(link))
    assert env.localtime_target is not None and env.localtime_target.endswith("zoneinfo/Europe/Lisbon")
    monkeypatch.setattr(env_module, "LOCALTIME_LINK", str(tmp_path / "missing"))
    assert env.localtime_target is None


# -- the fakes behave like the real ports, and launchctl is unreachable from tests ------------


def test_the_fakes_implement_the_new_members() -> None:
    from tests.fakes.setup_fakes import FakeEnvironment, FakeFs

    fake_env = FakeEnvironment()
    assert fake_env.uid == 501
    assert fake_env.localtime_target == "/var/db/timezone/zoneinfo/Europe/Lisbon"
    files = FakeFs({Path("/s/runner/a.log"): b"a", Path("/s/runner/spool/b.mp4"): b"b", Path("/s/db"): b"d"})
    assert files.remove(Path("/s/db")) is True and files.remove(Path("/s/db")) is False
    assert files.remove_tree(Path("/s/runner"), inside=Path("/s")) is True
    assert files.files == {}
    assert files.remove_tree(Path("/s/runner"), inside=Path("/s")) is False


def test_a_real_launchctl_call_is_blocked_by_the_test_guard() -> None:
    with pytest.raises(BaseException, match="launchctl") as raised:
        SubprocessRunner().run(["/nonexistent/dir/launchctl", "print", "gui/501/anything"])
    assert "launchctl" in str(raised.value)


def test_other_programs_still_run_through_the_runner() -> None:
    result = SubprocessRunner().run([sys.executable, "-c", "print('ok')"])
    assert result.returncode == 0 and result.stdout.strip() == "ok"

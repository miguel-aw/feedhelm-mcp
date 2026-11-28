"""`autoreply remove`: preview, one confirmation, nothing left behind, history kept, escapes refused."""

import os
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.lifecycle import RemoveOutcome, remove_everything
from feedhelm_mcp.autoreply.paths import autoreply_dir, consent_exists, db_path
from feedhelm_mcp.config.paths import config_dir, state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from tests.fakes.autoreply_cli import CliEnv, files_under, make_env, open_store, run
from tests.fakes.setup_fakes import FakeFs


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> CliEnv:
    return make_env(monkeypatch, tmp_path)


def _out(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


def _turn_on_with_rows(monkeypatch: pytest.MonkeyPatch, env: CliEnv, rows: int = 3) -> None:
    _, go = run(monkeypatch, env, "enable", answers=["yes"])
    assert go() == 0
    store = open_store()
    for n in range(rows):
        store.ingest(
            comment_id=f"1800000000{n}",
            media_id="17900000001",
            ig_user_id="1784000000",
            username_key=f"fan{n}",
            text="hello",
            commented_at=999_000.0,
        )
    store.close()
    state_dir().mkdir(parents=True, exist_ok=True)
    (state_dir() / AUDIT_FILE_NAME).write_text('{"event":"done"}\n', encoding="utf-8")


def test_remove_leaves_no_autoreply_artifact_and_keeps_the_audit_log(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_state = files_under(state_dir().parent)
    baseline_config = files_under(config_dir().parent) if config_dir().parent.exists() else set()
    _turn_on_with_rows(monkeypatch, env)
    assert consent_exists(state_dir()) and env.rules.exists()
    capsys.readouterr()
    terminal, go = run(monkeypatch, env, "remove", answers=["yes"])
    assert go() == 0
    assert terminal.asked == 1
    assert t("autoreply.cli.remove_done", "en") in _out(capsys)
    state_after = files_under(state_dir().parent)
    assert state_after - baseline_state == {f"{state_dir().name}/{AUDIT_FILE_NAME}"}
    config_after = files_under(config_dir().parent) if config_dir().parent.exists() else set()
    assert config_after == baseline_config
    for root in (state_dir(), config_dir()):
        if root.exists():
            assert not [p for p in root.rglob("*") if "autoreply" in p.name]
    assert not consent_exists(state_dir()) and not autoreply_dir(state_dir()).exists()
    assert not env.rules.exists()
    assert (state_dir() / AUDIT_FILE_NAME).read_text(encoding="utf-8") == '{"event":"done"}\n'


def test_the_preview_shows_counts_and_says_the_audit_log_stays(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    _turn_on_with_rows(monkeypatch, env, rows=3)
    capsys.readouterr()
    _, go = run(monkeypatch, env, "remove", answers=["no"])
    assert go() == 0
    text = _out(capsys)
    assert t("autoreply.cli.remove_preview", "en", rows=3, rules=t("autoreply.cli.word_yes", "en")) in text
    assert "activity log" in text
    assert consent_exists(state_dir()) and env.rules.exists()


@pytest.mark.parametrize("answer", ["", "no", "nope"])
def test_remove_needs_a_clear_yes(monkeypatch: pytest.MonkeyPatch, env: CliEnv, answer: str) -> None:
    _turn_on_with_rows(monkeypatch, env)
    _, go = run(monkeypatch, env, "remove", answers=[answer])
    assert go() == 0
    assert consent_exists(state_dir()) and env.rules.exists()


def test_remove_without_a_terminal_refuses_unless_yes(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _turn_on_with_rows(monkeypatch, env)
    terminal, go = run(monkeypatch, env, "remove", tty=False)
    assert go() == 1
    assert terminal.asked == 0 and consent_exists(state_dir())
    _, go = run(monkeypatch, env, "remove", "--yes", tty=False)
    assert go() == 0
    assert not consent_exists(state_dir())


def test_remove_with_nothing_there_says_so(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, capsys: pytest.CaptureFixture[str]
) -> None:
    terminal, go = run(monkeypatch, env, "remove")
    assert go() == 0
    assert terminal.asked == 0
    assert t("autoreply.cli.nothing_to_remove", "en") in _out(capsys)


def test_remove_after_disable_still_removes_everything(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _turn_on_with_rows(monkeypatch, env)
    _, go = run(monkeypatch, env, "disable")
    assert go() == 0
    _, go = run(monkeypatch, env, "remove", "--yes")
    assert go() == 0
    assert not autoreply_dir(state_dir()).exists() and not env.rules.exists()


def test_turning_it_on_again_after_removal_starts_clean(monkeypatch: pytest.MonkeyPatch, env: CliEnv) -> None:
    _turn_on_with_rows(monkeypatch, env, rows=2)
    _, go = run(monkeypatch, env, "remove", "--yes")
    assert go() == 0
    _, go = run(monkeypatch, env, "enable", "--yes")
    assert go() == 0
    assert open_store().count_rows() == 0


def test_a_symlinked_autoreply_folder_is_refused_and_its_target_untouched(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _turn_on_with_rows(monkeypatch, env)
    real = autoreply_dir(state_dir())
    elsewhere = tmp_path / "elsewhere"
    real.rename(elsewhere)
    (elsewhere / "precious.txt").write_text("keep", encoding="utf-8")
    real.symlink_to(elsewhere, target_is_directory=True)
    capsys.readouterr()
    _, go = run(monkeypatch, env, "remove", "--yes")
    assert go() == 1
    assert (elsewhere / "precious.txt").read_text(encoding="utf-8") == "keep"
    assert (elsewhere / db_path(state_dir()).name).exists()
    assert env.rules.exists()  # nothing was removed before the refusal
    assert t("autoreply.cli.remove_refused", "en") in _out(capsys)


def test_a_symlinked_rules_file_is_refused_before_anything_is_deleted(
    monkeypatch: pytest.MonkeyPatch, env: CliEnv, tmp_path: Path
) -> None:
    _turn_on_with_rows(monkeypatch, env)
    target = tmp_path / "other-rules.toml"
    target.write_text("version = 1\n", encoding="utf-8")
    env.rules.unlink()
    env.rules.symlink_to(target)
    _, go = run(monkeypatch, env, "remove", "--yes")
    assert go() == 1
    assert target.read_text(encoding="utf-8") == "version = 1\n"
    assert consent_exists(state_dir())


def test_removal_goes_through_the_fs_port_and_asks_it_to_stay_inside_the_state_folder() -> None:
    state = Path("/fake/state")
    config = Path("/fake/config")
    fs = FakeFs(
        {
            state / "autoreply" / "autoreply.db": b"x",
            state / "autoreply" / "PAUSED": b"",
            config / "autoreply-rules.toml": b"version = 1\n",
            state / AUDIT_FILE_NAME: b"audit\n",
        }
    )
    result = remove_everything(fs, state, config)
    assert result is RemoveOutcome.REMOVED
    assert sorted(fs.files) == [state / AUDIT_FILE_NAME]


def test_an_os_level_refusal_is_reported_not_raised() -> None:
    class Refusing(FakeFs):
        def remove_tree(self, path: Path, *, inside: Path) -> bool:
            raise OSError("refusing to remove a folder outside the allowed root")

    fs = Refusing({Path("/fake/state/autoreply/autoreply.db"): b"x"})
    assert remove_everything(fs, Path("/fake/state"), Path("/fake/config")) is RemoveOutcome.REFUSED


def test_the_audit_log_path_is_never_inside_what_is_removed() -> None:
    assert AUDIT_FILE_NAME not in str(autoreply_dir(Path("/s")))
    assert os.sep not in AUDIT_FILE_NAME

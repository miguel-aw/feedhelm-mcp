"""Kill switch: four independent conditions, evaluated by a stat each time, fail closed (AUTO-06)."""

import os
from pathlib import Path

from feedhelm_mcp.autoreply.killswitch import ResumeOutcome, pause, paused, resume
from feedhelm_mcp.autoreply.paths import paused_flag_path
from feedhelm_mcp.autoreply.store import AutoreplyStore
from tests.test_autoreply_store import add, make


def enabled(tmp_path: Path) -> tuple[AutoreplyStore, Path]:
    store, clock = make(tmp_path)
    store.kv_set("enabled_at", str(clock.t))
    return store, tmp_path / "ar"


def test_running_only_with_consent_no_flag_no_db_flag_not_halted(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    assert paused(state, store, runner_halted=False) is False


def test_each_condition_alone_pauses(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    assert paused(state, store, runner_halted=True) is True
    store.kv_set("paused", "1")
    assert paused(state, store, runner_halted=False) is True
    store.kv_delete("paused")
    paused_flag_path(state).touch()
    assert paused(state, store, runner_halted=False) is True
    paused_flag_path(state).unlink()
    store.kv_delete("enabled_at")
    assert paused(state, store, runner_halted=False) is True
    assert paused(state, None, runner_halted=False) is True


def test_a_flag_created_between_two_calls_is_seen(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    assert paused(state, store, runner_halted=False) is False
    paused_flag_path(state).touch()
    assert paused(state, store, runner_halted=False) is True


def test_a_symlinked_flag_pauses(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    target = tmp_path / "elsewhere"
    target.touch()
    os.symlink(target, paused_flag_path(state))
    assert paused(state, store, runner_halted=False) is True


def test_an_unreadable_folder_pauses(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    folder = paused_flag_path(state).parent
    folder.chmod(0o000)
    try:
        assert paused(state, store, runner_halted=False) is True
    finally:
        folder.chmod(0o700)


def test_pause_creates_both_and_resume_removes_both(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    add(store, "1")
    pause(state, store)
    assert paused_flag_path(state).is_file() and store.kv_get("paused") is not None
    assert paused(state, store, runner_halted=False) is True
    assert resume(state, store, runner_halted=False) is ResumeOutcome.RESUMED
    assert not paused_flag_path(state).exists() and store.kv_get("paused") is None
    assert paused(state, store, runner_halted=False) is False
    assert store.count_rows() == 1  # nothing deleted


def test_resume_refuses_while_the_runner_is_halted(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    pause(state, store)
    assert resume(state, store, runner_halted=True) is ResumeOutcome.STILL_HALTED
    assert paused_flag_path(state).exists() and store.kv_get("paused") is not None


def test_pause_is_idempotent(tmp_path: Path) -> None:
    store, state = enabled(tmp_path)
    pause(state, store)
    pause(state, store)
    assert paused(state, store, runner_halted=False) is True

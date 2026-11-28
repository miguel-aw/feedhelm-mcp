"""Cross-process lock helper: non-blocking flock, private file, no symlink following."""

import os
import stat
import sys
from pathlib import Path

import pytest

from feedhelm_mcp.safety.process_lock import try_lock, wait_lock
from tests.fakes.clock import FakeClock

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX")


@posix_only
def test_second_try_lock_in_the_same_process_gets_none(tmp_path: Path) -> None:
    path = tmp_path / "run" / "tick.lock"
    first = try_lock(path)
    assert first is not None
    assert try_lock(path) is None
    first.release()


@posix_only
def test_release_lets_the_next_one_in_and_double_release_is_harmless(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    first = try_lock(path)
    assert first is not None
    first.release()
    first.release()
    second = try_lock(path)
    assert second is not None
    second.release()


@posix_only
def test_context_manager_releases(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    handle = try_lock(path)
    assert handle is not None
    with handle:
        assert try_lock(path) is None
    again = try_lock(path)
    assert again is not None
    again.release()


@posix_only
def test_file_is_private_and_missing_parent_is_created_private(tmp_path: Path) -> None:
    path = tmp_path / "newdir" / "x.lock"
    handle = try_lock(path)
    assert handle is not None
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    handle.release()


@posix_only
def test_a_symlink_at_the_lock_path_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("keep me")
    link = tmp_path / "x.lock"
    os.symlink(target, link)
    with pytest.raises(OSError):
        try_lock(link)
    assert target.read_text() == "keep me"


@posix_only
async def test_wait_lock_gives_up_after_about_the_wait(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    held = try_lock(path)
    assert held is not None
    clock = FakeClock(0.0)
    got = await wait_lock(path, 2.0, clock.sleep, clock.now)
    assert got is None
    assert 2.0 <= clock.now() <= 2.5 and clock.sleeps
    held.release()


@posix_only
async def test_wait_lock_zero_is_exactly_one_try(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    held = try_lock(path)
    assert held is not None
    clock = FakeClock(0.0)
    assert await wait_lock(path, 0, clock.sleep, clock.now) is None
    assert clock.sleeps == []
    held.release()
    free = await wait_lock(path, 0, clock.sleep, clock.now)
    assert free is not None
    free.release()


@posix_only
async def test_wait_lock_succeeds_when_released_during_the_wait(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    held = try_lock(path)
    assert held is not None
    clock = FakeClock(0.0)
    real_sleep = clock.sleep

    async def sleep_and_release(seconds: float) -> None:
        await real_sleep(seconds)
        held.release()

    got = await wait_lock(path, 5.0, sleep_and_release, clock.now)
    assert got is not None
    got.release()


async def test_win32_returns_a_noop_handle_and_touches_no_file(tmp_path: Path) -> None:
    path = tmp_path / "never.lock"
    one = try_lock(path, platform="win32")
    two = try_lock(path, platform="win32")
    assert one is not None and two is not None
    one.release()
    assert not path.exists()
    clock = FakeClock(0.0)
    assert await wait_lock(path, 1.0, clock.sleep, clock.now, platform="win32") is not None

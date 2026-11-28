"""LazyGuard takes a cross-process write lock around real Meta writes (Phase 8)."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import SafetyContext, build_safety_context
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.process_lock import try_lock
from feedhelm_mcp.safety.wiring import LazyGuard, build_guard
from tests.fakes.clock import FakeClock

REQ = WriteRequest(tool="demo_write", capability="comments", args={"x": "1"})


class Inner:
    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    async def run(self, req: WriteRequest, **_: Any) -> WriteOutcome:
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return WriteOutcome(status="done", result_id="1", message_key="write.done")


def rig(wait: float | None = None) -> tuple[LazyGuard, Inner, SafetyContext, FakeClock]:
    settings = load_settings(overrides={"ig_user_id": "1784000000"}).settings
    safety = build_safety_context(settings, Redactor(), SystemWallClock())
    clock = FakeClock(0.0)
    guard = build_guard(
        settings,
        safety,
        reader_factory=lambda: None,  # type: ignore[arg-type,return-value]
        writer_factory=lambda: None,  # type: ignore[arg-type,return-value]
        lock_wait_seconds=wait,
        sleep=clock.sleep,
        monotonic=clock.now,
    )
    inner = Inner()
    guard._guard = inner  # type: ignore[assignment]
    return guard, inner, safety, clock


async def go(guard: LazyGuard, req: WriteRequest = REQ, *, dry_run: bool = False) -> WriteOutcome:
    return await guard.run(
        req,
        preview=None,  # type: ignore[arg-type]
        execute=None,  # type: ignore[arg-type]
        dry_run=dry_run,
        confirm_token=None,
        idempotency_key=None,
    )


async def test_real_write_takes_and_releases_the_lock(tmp_path: Path) -> None:
    guard, inner, safety, _ = rig()
    assert (await go(guard)).status == "done"
    lock = safety.state_dir / "write-lock"
    assert lock.exists()
    free = try_lock(lock)
    assert free is not None  # released after the run
    free.release()
    assert inner.calls == 1


async def test_lock_is_released_when_the_run_raises() -> None:
    guard, inner, safety, _ = rig()
    inner.fail = True
    with pytest.raises(RuntimeError):
        await go(guard)
    free = try_lock(safety.state_dir / "write-lock")
    assert free is not None
    free.release()


async def test_busy_lock_refuses_after_the_wait_and_never_executes() -> None:
    guard, inner, safety, clock = rig(wait=3)
    held = try_lock(safety.state_dir / "write-lock")
    assert held is not None
    with pytest.raises(SafetyProblem) as problem:
        await go(guard)
    assert problem.value.key == "write.busy_scheduled"
    assert inner.calls == 0 and clock.now() >= 3
    held.release()


async def test_wait_zero_is_one_try() -> None:
    guard, _, safety, clock = rig(wait=0)
    held = try_lock(safety.state_dir / "write-lock")
    assert held is not None
    with pytest.raises(SafetyProblem):
        await go(guard)
    assert clock.sleeps == []
    held.release()


async def test_default_wait_comes_from_settings() -> None:
    guard, _, safety, clock = rig(wait=None)
    held = try_lock(safety.state_dir / "write-lock")
    assert held is not None
    with pytest.raises(SafetyProblem):
        await go(guard)
    assert 10 <= clock.now() <= 10.5  # write_lock_wait_seconds default
    held.release()


async def test_dry_run_and_local_writes_never_wait() -> None:
    guard, inner, safety, clock = rig(wait=3)
    held = try_lock(safety.state_dir / "write-lock")
    assert held is not None
    assert (await go(guard, dry_run=True)).status == "done"
    assert (await go(guard, replace(REQ, local=True))).status == "done"
    assert inner.calls == 2 and clock.sleeps == []
    held.release()


def test_busy_message_is_in_both_languages() -> None:
    entry = MESSAGES["write.busy_scheduled"]
    assert entry["en"] and entry["pt-BR"]  # type: ignore[index]

"""One write at a time: the LazyGuard lock serializes real writes, never dry-runs."""

from typing import Any

import anyio
import pytest

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import build_safety_context
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.wiring import LazyGuard

REQ = WriteRequest(tool="demo_write", capability="comments", args={"x": "1"})


class FakeInner:
    """Stands in for WriteGuard: records order and lets each call wait on its own event."""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.gates: dict[str, anyio.Event] = {}
        self.fail: set[str] = set()

    async def run(self, req: WriteRequest, *, execute: Any, dry_run: bool, **_: Any) -> WriteOutcome:
        name: str = execute
        self.log.append(f"start-{name}")
        if name in self.gates:
            await self.gates[name].wait()
        self.log.append(f"end-{name}")
        if name in self.fail:
            raise RuntimeError("boom")
        return None  # type: ignore[return-value]


@pytest.fixture
def rig() -> tuple[LazyGuard, FakeInner]:
    settings = load_settings(overrides={"ig_user_id": "1784000000"}).settings
    safety = build_safety_context(settings, Redactor(), SystemWallClock())
    guard = LazyGuard(settings, safety, lambda: None, lambda: None)  # type: ignore[arg-type,return-value]
    inner = FakeInner()
    guard._guard = inner  # type: ignore[assignment]
    return guard, inner


async def _run(guard: LazyGuard, name: str, *, dry_run: bool = False) -> None:
    await guard.run(
        REQ,
        preview=None,  # type: ignore[arg-type]
        execute=name,  # type: ignore[arg-type]
        dry_run=dry_run,
        confirm_token=None,
        idempotency_key=None,
    )


async def test_second_write_waits_for_the_first(rig: tuple[LazyGuard, FakeInner]) -> None:
    guard, inner = rig
    inner.gates["one"] = anyio.Event()
    async with anyio.create_task_group() as tg:
        tg.start_soon(_run, guard, "one")
        await anyio.wait_all_tasks_blocked()
        tg.start_soon(_run, guard, "two")
        await anyio.wait_all_tasks_blocked()
        assert inner.log == ["start-one"]
        inner.gates["one"].set()
    assert inner.log == ["start-one", "end-one", "start-two", "end-two"]


async def test_failing_write_releases_the_lock(rig: tuple[LazyGuard, FakeInner]) -> None:
    guard, inner = rig
    inner.fail.add("one")
    with pytest.raises(RuntimeError):
        await _run(guard, "one")
    await _run(guard, "two")
    assert inner.log == ["start-one", "end-one", "start-two", "end-two"]


async def test_dry_run_is_not_blocked_by_a_long_write(rig: tuple[LazyGuard, FakeInner]) -> None:
    guard, inner = rig
    inner.gates["one"] = anyio.Event()
    async with anyio.create_task_group() as tg:
        tg.start_soon(_run, guard, "one")
        await anyio.wait_all_tasks_blocked()
        await _run(guard, "peek", dry_run=True)
        assert inner.log == ["start-one", "start-peek", "end-peek"]
        inner.gates["one"].set()


async def test_lock_is_per_instance(rig: tuple[LazyGuard, FakeInner]) -> None:
    guard, _ = rig
    other = LazyGuard(guard._settings, guard._safety, lambda: None, lambda: None)  # type: ignore[arg-type,return-value]
    assert guard._lock is not other._lock

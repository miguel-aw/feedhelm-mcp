"""The runner over fakes: tmp state, fake wall clock, fake Graph (respx), the real WriteGuard.

The rig builds the same pieces as `compose_publish` but with a fake wall clock and fake DNS, then
hands a TickDeps to `run_tick`. Nothing here touches a real network, keychain or launchd.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from feedhelm_mcp.compose import PublishStack
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.jobs import LazyPublishJobs, PublishJobs
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.runner.deps import TickDeps
from feedhelm_mcp.runner.replay import ReplayContext
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.context import build_safety_context
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.wiring import build_guard
from feedhelm_mcp.scheduling.model import NewSchedule, ReplayTool, ScheduledItem
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeClock, FakeWallClock
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.publish_graph import IG
from tests.fakes.resolver import FakeResolver

HOSTS = {"media.example.test": ["93.184.216.34"]}
IMAGE_ARGS: dict[str, Any] = {
    "image_url": "https://media.example.test/a.jpg",
    "caption": "Hello from a test",
    "is_ai_generated": True,
    "alt_text": None,
}
DEFAULTS: dict[str, Any] = {
    "ig_user_id": IG,
    "write_capabilities": ["publish"],
    "write_min_interval_seconds": 0,
    "min_request_interval_seconds": 0,
    "write_cap_per_hour": 30,
    "write_cap_per_day": 100,
    "write_burst_max": 50,
    "write_burst_window_seconds": 60,
}


@dataclass
class ScheduleRig:
    settings: Settings
    rt: ReadRuntime
    wall: FakeWallClock
    clock: FakeClock
    stack: PublishStack
    store: ScheduleStore
    deps: TickDeps
    state_dir: Path
    resolver: FakeResolver
    counter: list[int]
    net: FakeClock

    @property
    def jobs(self) -> PublishJobs:
        return self.stack.deps.jobs.store()

    @property
    def now(self) -> float:
        return self.wall.now().timestamp()

    def add(
        self,
        *,
        due_in: float = -30.0,
        tool: ReplayTool = "publish_image",
        args: dict[str, Any] | None = None,
        spool_name: str | None = None,
        taint: bool = False,
    ) -> ScheduledItem:
        """Queue an item due `due_in` seconds from now (negative = already due)."""
        business = IMAGE_ARGS if args is None else args
        self.counter[0] += 1
        result = self.store.insert(
            NewSchedule(
                replay_tool=tool,
                kind="image",
                args=dict(business),
                payload_hash=canonical_hash(tool, dict(business)),
                request_key=f"request-key-{self.counter[0]:04d}",
                scheduled_at=self.now + due_in,
                display_tz="UTC",
                ig_user_id=IG,
                after_untrusted_read=taint,
                spool_name=spool_name,
            )
        )
        return result.item

    def new_process(self, seconds_later: float = 3600.0) -> None:
        """What the next tick process has: a fresh in-memory write pacer, and the Graph client's own
        block clock moved on (a real new process has no memory of an earlier cooldown)."""
        self.net.advance(seconds_later)
        guard = build_guard(
            self.settings,
            self.stack.safety,
            reader_factory=self.rt.reader,
            writer_factory=self.rt.writer,
            lock_wait_seconds=0.0,
        )
        self.deps = replace(self.deps, stack=replace(self.stack, guard=guard))

    def audit_lines(self) -> list[dict[str, Any]]:
        path = self.state_dir / AUDIT_FILE_NAME
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]


@asynccontextmanager
async def schedule_rig(
    tmp_path: Path, canary: str, *, token: bool = True, **overrides: Any
) -> AsyncIterator[ScheduleRig]:
    settings = Settings(**{**DEFAULTS, **overrides})
    redactor = Redactor()
    redactor.register(canary)
    net = FakeClock()
    source = "env" if token else None
    rt = ReadRuntime(
        settings,
        SecretStr(canary) if token else None,
        redactor,
        "en",
        token_source=source,
        clock=net.now,
        sleep=net.sleep,
    )
    wall = FakeWallClock()
    clock = FakeClock(0.0)
    safety = build_safety_context(settings, redactor, wall)
    guard = build_guard(
        settings, safety, reader_factory=rt.reader, writer_factory=rt.writer, lock_wait_seconds=0.0
    )
    resolver = FakeResolver(HOSTS)
    deps = PublishDeps(
        jobs=LazyPublishJobs(lambda: safety.state_dir, wall),
        clock=wall,
        monotonic=clock.now,
        sleep=clock.sleep,
        resolver=resolver,
    )
    ports = make_ports(FakeObjectStore(), tmp_path / "home", HeadRecorder())
    stack = PublishStack(rt, safety, guard, deps, ports, source)
    store = ScheduleStore(open_db(safety.state_dir / SAFETY_DB_NAME), wall)
    replay = ReplayContext(
        settings=settings,
        state_dir=safety.state_dir,
        resolver=resolver,
        file_ports=ports,
        resumable_uploader=None,
    )
    tick_deps = TickDeps(settings=settings, store=store, stack=stack, replay=replay, clock=wall)
    async with rt.session():
        yield ScheduleRig(
            settings, rt, wall, clock, stack, store, tick_deps, safety.state_dir, resolver, [0], net
        )

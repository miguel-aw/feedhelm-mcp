"""A ready-made publish executor over fakes: tmp state dir, fake clocks, runtime over respx."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.executor import PublishExecutor
from feedhelm_mcp.publish.jobs import LazyPublishJobs, PublishJobs
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeClock, FakeWallClock
from tests.fakes.publish_graph import IG

DEFAULTS: dict[str, Any] = {
    "ig_user_id": IG,
    "min_request_interval_seconds": 0,
    "write_min_interval_seconds": 0,
}


@dataclass
class PublishRig:
    settings: Settings
    rt: ReadRuntime
    deps: PublishDeps
    executor: PublishExecutor
    clock: FakeClock
    wall: FakeWallClock
    state_dir: Path

    @property
    def jobs(self) -> PublishJobs:
        return self.deps.jobs.store()

    @property
    def reader(self) -> ReadOnlyGraph:
        return self.rt.reader()

    @property
    def writer(self) -> GraphWriter:
        return self.rt.writer()


@asynccontextmanager
async def publish_rig(tmp_path: Path, canary: str, **overrides: Any) -> AsyncIterator[PublishRig]:
    settings = Settings(**{**DEFAULTS, **overrides})
    redactor = Redactor()
    redactor.register(canary)
    net_clock = FakeClock()  # the Graph client's own clock: never spends the publish budget
    rt = ReadRuntime(
        settings,
        SecretStr(canary),
        redactor,
        "en",
        token_source="env",
        clock=net_clock.now,
        sleep=net_clock.sleep,
    )
    clock = FakeClock(0.0)
    wall = FakeWallClock()
    state_dir = tmp_path / "pubstate"
    state_dir.mkdir(exist_ok=True)

    async def resolver(host: str) -> list[str]:
        return ["93.184.216.34"]

    deps = PublishDeps(
        jobs=LazyPublishJobs(lambda: state_dir, wall),
        clock=wall,
        monotonic=clock.now,
        sleep=clock.sleep,
        resolver=resolver,
    )
    async with rt.session():
        yield PublishRig(
            settings, rt, deps, PublishExecutor(settings, deps, rt.reader(), IG), clock, wall, state_dir
        )

"""The schedule tools over the real MCP protocol: fake Graph (respx), fake wall clock and DNS, tmp state.

The runner status and the platform are injected, so no test starts a real launchctl.
"""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from feedhelm_mcp.compose import PublishStack
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.i18n.catalog import Lang
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.file_ports import FilePorts, build_cleanup
from feedhelm_mcp.publish.jobs import LazyPublishJobs
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.runner.deps import TickDeps
from feedhelm_mcp.runner.replay import ReplayContext
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.context import SafetyContext, build_safety_context
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.tokens_issue import issue
from feedhelm_mcp.safety.wiring import build_guard
from feedhelm_mcp.scheduling.model import ScheduledItem
from feedhelm_mcp.scheduling.status import RunnerStatus
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule import schedule_specs
from feedhelm_mcp.tools.schedule_list import schedule_list_specs
from feedhelm_mcp.tools.schedule_manage import schedule_manage_specs
from feedhelm_mcp.tools.schedule_run import ScheduleDeps
from tests.fakes.clock import FakeClock, FakeWallClock
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.publish_graph import IG
from tests.fakes.resolver import FakeResolver
from tests.mcp_harness import call_tool, list_tools, result_json

HOSTS = {"media.example.test": ["93.184.216.34"], "intranet.example.test": ["10.0.0.5"]}
ZONE = "America/Sao_Paulo"
GOOD_RUNNER = RunnerStatus(
    platform_supported=True,
    installed=True,
    loaded=True,
    program_exists=True,
    last_tick_at=None,
    halted_reason=None,
    blocked_until=None,
)


class ScheduleToolRig:
    def __init__(
        self,
        canary: str,
        ports: FilePorts | None = None,
        *,
        platform: str = "darwin",
        runner: RunnerStatus | None = None,
        token: bool = True,
        **overrides: Any,
    ) -> None:
        self.canary = canary
        self.lang: Lang = overrides.pop("lang", "en")
        defaults: dict[str, Any] = {
            "ig_user_id": IG,
            "write_capabilities": ["publish"],
            "timezone": ZONE,
            "write_min_interval_seconds": 0,
            "min_request_interval_seconds": 0,
            "write_cap_per_hour": 30,
            "write_cap_per_day": 100,
            "write_burst_max": 50,
            "write_burst_window_seconds": 60,
        }
        loaded = load_settings(overrides={**defaults, **overrides})
        self.settings = loaded.settings
        self.redactor = Redactor()
        self.redactor.register(canary)
        net = FakeClock()
        self.rt = ReadRuntime(
            self.settings, SecretStr(canary) if token else None, self.redactor, self.lang,
            token_source="env" if token else None, clock=net.now, sleep=net.sleep,
        )  # fmt: skip
        self.wall = FakeWallClock()
        self.safety: SafetyContext = build_safety_context(self.settings, self.redactor, self.wall)
        guard = build_guard(
            self.settings, self.safety, reader_factory=self.rt.reader, writer_factory=self.rt.writer
        )
        self.guard = guard
        self.ports = ports or make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
        self.clock = FakeClock(0.0)
        self.resolver = FakeResolver(HOSTS)
        self.deps = PublishDeps(
            jobs=LazyPublishJobs(lambda: self.safety.state_dir, self.wall),
            clock=self.wall,
            monotonic=self.clock.now,
            sleep=self.clock.sleep,
            resolver=self.resolver,
            cleanup=build_cleanup(ports) if ports is not None else None,
        )
        status = replace(runner or GOOD_RUNNER, platform_supported=platform == "darwin")
        self.runner_status = status
        settings = self.settings
        self.sdeps = ScheduleDeps(
            store=lambda: self.store,
            runner_status=lambda: self.runner_status,
            taint_probe=lambda: self.safety.taint.recent(self.wall.now(), settings.taint_window_seconds),
            clock=self.wall,
            state_dir=self.safety.state_dir,
        )
        specs = build_read_specs(
            self.rt,
            loaded,
            "0.1.0",
            extra=[
                *schedule_specs(self.rt, guard, self.settings, self.deps, self.sdeps, ports),
                *schedule_manage_specs(self.rt, guard, self.settings, self.deps, self.sdeps),
                *schedule_list_specs(self.rt, self.settings, self.sdeps),
            ],
            safety=self.safety,
        )
        self.server = build_server(
            specs,
            self.redactor,
            "0.1.0",
            lifespan=self.rt.session,
            error_text=make_error_text(self.lang, self.settings.graph_host),
        )
        self.seen: list[str] = []

    @property
    def store(self) -> ScheduleStore:
        return ScheduleStore(open_db(state_dir() / SAFETY_DB_NAME), self.wall)

    def tick_deps(self) -> TickDeps:
        """What one runner pass needs, built from the same pieces the tools use."""
        stack = PublishStack(self.rt, self.safety, self.guard, self.deps, self.ports, "env")
        replay = ReplayContext(
            settings=self.settings,
            state_dir=self.safety.state_dir,
            resolver=self.resolver,
            file_ports=self.ports,
            resumable_uploader=None,
        )
        return TickDeps(settings=self.settings, store=self.store, stack=stack, replay=replay, clock=self.wall)

    def rows(self) -> list[ScheduledItem]:
        return self.store.list_items(include_done=True)

    async def tools(self) -> list[Any]:
        return await list_tools(self.server)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        result = await call_tool(self.server, name, args)
        self.seen.append(result_json(result))
        return result

    def token_for(self, pending_id: str) -> str:
        return issue(open_db(state_dir() / SAFETY_DB_NAME), self.safety.clock, pending_id, 600)

    def audit_events(self) -> list[dict[str, Any]]:
        path = state_dir() / AUDIT_FILE_NAME
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]


def data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None, result
    return dict(result.structured_content)


def text_of(result: Any) -> str:
    return "".join(getattr(b, "text", "") for b in result.content)

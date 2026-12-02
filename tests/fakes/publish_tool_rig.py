"""The publish tools over the real MCP protocol: fake Graph (respx), fake clocks and DNS, tmp state."""

import json
from typing import Any

from pydantic import SecretStr

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.i18n.catalog import Lang
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.file_ports import FilePorts, build_cleanup
from feedhelm_mcp.publish.jobs import LazyPublishJobs, PublishJobs
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import build_safety_context
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.tokens_issue import issue
from feedhelm_mcp.safety.wiring import build_guard
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.publish import publish_specs
from feedhelm_mcp.tools.publish_file import publish_file_specs
from feedhelm_mcp.tools.publish_image_file import publish_image_file_specs
from feedhelm_mcp.tools.publish_story import publish_story_file_specs, publish_story_specs
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.undo import undo_specs
from tests.fakes.clock import FakeClock, FakeWallClock
from tests.fakes.publish_graph import IG
from tests.fakes.resolver import FakeResolver
from tests.mcp_harness import call_tool, list_tools, result_json

HOSTS = {"media.example.test": ["93.184.216.34"], "intranet.example.test": ["10.0.0.5"]}


class PublishToolRig:
    def __init__(
        self, canary: str, ports: FilePorts | None = None, with_undo: bool = False, **overrides: Any
    ) -> None:
        self.canary = canary
        self.lang: Lang = overrides.pop("lang", "en")
        rupload = overrides.pop("rupload_transport", None)
        defaults: dict[str, Any] = {
            "ig_user_id": IG,
            "write_capabilities": ["publish"],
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
            self.settings, SecretStr(canary), self.redactor, self.lang, token_source="env",
            clock=net.now, sleep=net.sleep, rupload_transport=rupload,
        )  # fmt: skip
        safety = build_safety_context(self.settings, self.redactor, SystemWallClock())
        guard = build_guard(
            self.settings, safety, reader_factory=self.rt.reader, writer_factory=self.rt.writer
        )
        self.clock = FakeClock(0.0)
        self.wall = FakeWallClock()
        self.resolver = FakeResolver(HOSTS)
        self.deps = PublishDeps(
            jobs=LazyPublishJobs(lambda: safety.state_dir, self.wall),
            clock=self.wall,
            monotonic=self.clock.now,
            sleep=self.clock.sleep,
            resolver=self.resolver,
            cleanup=build_cleanup(ports) if ports is not None else None,
        )
        specs = build_read_specs(
            self.rt,
            loaded,
            "0.1.0",
            extra=[
                *publish_specs(self.rt, guard, self.settings, self.deps),
                *publish_story_specs(self.rt, guard, self.settings, self.deps),
                *(publish_file_specs(self.rt, guard, self.settings, self.deps, ports) if ports else []),
                *(publish_image_file_specs(self.rt, guard, self.settings, self.deps, ports) if ports else []),
                *(publish_story_file_specs(self.rt, guard, self.settings, self.deps, ports) if ports else []),
                *(undo_specs(self.rt, guard, self.settings) if with_undo else []),
            ],
            safety=safety,
        )
        self.server = build_server(
            specs,
            self.redactor,
            "0.1.0",
            lifespan=self.rt.session,
            error_text=make_error_text(self.lang, self.settings.graph_host),
        )
        self.seen: list[str] = []

    async def tools(self) -> list[Any]:
        return await list_tools(self.server)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        result = await call_tool(self.server, name, args)
        self.seen.append(result_json(result))
        return result

    @property
    def jobs(self) -> PublishJobs:
        return self.deps.jobs.store()

    def token_for(self, pending_id: str) -> str:
        return issue(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock(), pending_id, 600)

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

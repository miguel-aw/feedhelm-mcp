"""The Phase 7 write tools over the real MCP protocol, built by the production build_write_specs."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import SecretStr

from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.i18n.catalog import Lang
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import build_safety_context
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.tokens_issue import issue
from feedhelm_mcp.safety.wiring import build_guard
from feedhelm_mcp.tools.comment_inbox import InboxDeps
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.writes import build_write_specs
from tests.fakes.clock import FakeClock
from tests.fakes.publish_graph import IG
from tests.mcp_harness import call_tool, list_tools, result_json

__all__ = ["EngageToolRig", "data", "text_of"]


class EngageToolRig:
    def __init__(self, canary: str, **overrides: Any) -> None:
        self.canary = canary
        self.lang: Lang = overrides.pop("lang", "en")
        with_inbox: bool = overrides.pop("autoreply", True)
        defaults: dict[str, Any] = {
            "ig_user_id": IG,
            "write_capabilities": ["comments"],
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
        self.now_offset = 0.0  # seconds added to the runtime clock, so a test can age a window
        self.rt = ReadRuntime(
            self.settings, SecretStr(canary), self.redactor, self.lang, token_source="env",
            clock=net.now, sleep=net.sleep, now=self._now,
        )  # fmt: skip
        safety = build_safety_context(self.settings, self.redactor, SystemWallClock())
        self.safety = safety
        guard = build_guard(
            self.settings, safety, reader_factory=self.rt.reader, writer_factory=self.rt.writer
        )
        specs = build_read_specs(
            self.rt,
            loaded,
            "0.1.0",
            extra=build_write_specs(
                self.rt,
                guard,
                self.settings,
                autoreply_deps=InboxDeps(state_dir(), safety.clock, StoreLimits.from_settings(self.settings))
                if with_inbox
                else None,
            ),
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

    def _now(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.now_offset)

    async def tools(self) -> list[Any]:
        return await list_tools(self.server)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        result = await call_tool(self.server, name, args)
        self.seen.append(result_json(result))
        return result

    def tainted(self) -> bool:
        """True when an untrusted-output read has marked the taint clock."""
        return self.safety.taint.recent(self.safety.clock.now(), 3600)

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

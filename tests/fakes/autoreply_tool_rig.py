"""The two inbox tools over the real MCP protocol, on top of the autoreply rig (same state, same clock)."""

import dataclasses
import json
from pathlib import Path
from typing import Any

from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.tools.comment_inbox import InboxDeps
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.writes import build_write_specs
from tests.fakes.autoreply_rig import AutoreplyRig
from tests.fakes.publish_graph import IG
from tests.mcp_harness import call_tool, list_tools, result_json


class AutoreplyToolRig:
    def __init__(
        self, rig: AutoreplyRig, *, state: Path | None = None, capabilities: list[str] | None = None
    ) -> None:
        base = rig.base
        caps = ["comments"] if capabilities is None else capabilities
        # The registry reads the enabled capabilities from `loaded`; the runtime and guard keep the rig's.
        loaded = dataclasses.replace(
            load_settings(overrides={"ig_user_id": IG, "write_capabilities": caps}),
            settings=base.settings.model_copy(update={"write_capabilities": caps}),
        )
        self.inbox = InboxDeps(
            state_dir=state or base.state_dir,
            clock=base.wall,
            limits=StoreLimits.from_settings(base.settings),
        )
        self.rig = rig
        self.safety = base.stack.safety
        specs = build_read_specs(
            base.rt,
            loaded,
            "0.1.0",
            extra=build_write_specs(base.rt, base.stack.guard, base.settings, autoreply_deps=self.inbox),
            safety=base.stack.safety,
        )
        self.server = build_server(
            specs,
            base.rt.redactor,
            "0.1.0",
            lifespan=base.rt.session,
            error_text=make_error_text("en", base.settings.graph_host),
        )
        self.seen: list[str] = []

    async def tools(self) -> list[Any]:
        return await list_tools(self.server)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        result = await call_tool(self.server, name, args)
        self.seen.append(result_json(result))
        return result

    def tainted(self) -> bool:
        return self.safety.taint.recent(self.safety.clock.now(), 3600)

    def audit_events(self) -> list[dict[str, Any]]:
        path = self.rig.state_dir / AUDIT_FILE_NAME
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

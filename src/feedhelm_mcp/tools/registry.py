"""All tool specs in one place: refuses to build if any label contradicts its flags, and
drops write tools whose capability is not enabled (they are never registered)."""

import dataclasses
import functools
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from feedhelm_mcp.config.settings import LoadedSettings
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import SafetyContext, build_safety_context
from feedhelm_mcp.safety.gate import assert_no_leaked_writes, enabled_capabilities, filter_specs
from feedhelm_mcp.tools.account import account_specs
from feedhelm_mcp.tools.audit import audit_specs
from feedhelm_mcp.tools.collaboration import collaboration_specs
from feedhelm_mcp.tools.comments import comments_specs
from feedhelm_mcp.tools.descriptions import label_problems
from feedhelm_mcp.tools.discovery import discovery_specs
from feedhelm_mcp.tools.insights import insights_specs
from feedhelm_mcp.tools.limits import limits_specs
from feedhelm_mcp.tools.media import media_specs
from feedhelm_mcp.tools.messages import messages_specs
from feedhelm_mcp.tools.permission_precheck import precheck_permission
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.status import status_specs


def _marking(spec: ToolSpec, safety: SafetyContext) -> ToolSpec:
    """Wrap an untrusted-output tool so a successful return marks the taint clock. functools.wraps
    keeps the signature, so the SDK input schema is identical."""
    if not spec.untrusted_output or not spec.read_only:  # a write's own output is not a fresh read
        return spec
    inner = spec.fn

    @functools.wraps(inner)
    async def marked(*args: Any, **kwargs: Any) -> Any:
        result = await inner(*args, **kwargs)
        safety.taint.mark_untrusted_read(safety.clock.now())
        return result

    return dataclasses.replace(spec, fn=marked)


def build_read_specs(
    rt: ReadRuntime,
    loaded: LoadedSettings,
    version: str,
    *,
    extra: Sequence[ToolSpec] = (),
    safety: SafetyContext | None = None,
    scheduler_line: Callable[[], Awaitable[str]] | None = None,
    autoreply_line: Callable[[], Awaitable[str | None]] | None = None,
    halt_notice: Callable[[], str | None] | None = None,
) -> list[ToolSpec]:
    context = safety or build_safety_context(loaded.settings, rt.redactor, SystemWallClock())
    specs = [
        *status_specs(
            loaded,
            rt.token_source,
            version,
            scheduler_line=scheduler_line,
            autoreply_line=autoreply_line,
            halt_notice=halt_notice,
            lang=rt.lang,
        ),
        *account_specs(rt),
        *media_specs(rt),
        *insights_specs(rt),
        *comments_specs(rt),
        *discovery_specs(rt),
        *collaboration_specs(rt),
        *messages_specs(rt),
        *audit_specs(rt),
        *limits_specs(rt),
        *extra,
    ]
    problems = [problem for spec in specs for problem in label_problems(spec)]
    if problems:
        raise ValueError("; ".join(problems))
    enabled = enabled_capabilities(loaded.settings)
    host = loaded.settings.graph_host
    visible = [
        _marking(precheck_permission(spec, host, context), context) for spec in filter_specs(specs, enabled)
    ]
    assert_no_leaked_writes(visible, enabled)  # defence in depth: a leak must stop the server
    return visible

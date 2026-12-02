"""Refuse a read tool BEFORE calling Meta when the token is known to lack its permission.

The granted scope names come only from the local cache `verify` and `doctor` write (see
safety/scope_cache.py). When the cache is missing or older than a day the permissions are unknown and
the tool runs as before, so a stale cache can never block a call that Meta would allow.
"""

import dataclasses
import functools
from typing import Any

from feedhelm_mcp.safety.context import SafetyContext
from feedhelm_mcp.safety.permissions import TOOL_REQUIREMENTS, missing_for_tool
from feedhelm_mcp.safety.scope_cache import granted_if_fresh, read_scope_cache
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.spec import ToolSpec


def precheck_permission(spec: ToolSpec, graph_host: str, safety: SafetyContext) -> ToolSpec:
    """Wrap a read tool so a known-missing permission stops it with one plain message, no Graph call."""
    if not spec.read_only or spec.name not in TOOL_REQUIREMENTS:
        return spec
    inner = spec.fn

    @functools.wraps(inner)
    async def checked(*args: Any, **kwargs: Any) -> Any:
        cache = read_scope_cache(safety.state_dir)
        granted = granted_if_fresh(cache, safety.clock.now().timestamp())
        missing = missing_for_tool(spec.name, graph_host, granted)
        if missing is not None:
            raise ToolProblem("tool.perm.missing", permission=missing)
        return await inner(*args, **kwargs)

    return dataclasses.replace(spec, fn=checked)

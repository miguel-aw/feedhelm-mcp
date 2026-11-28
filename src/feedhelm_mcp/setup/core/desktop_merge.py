"""Pure merge of one server entry into a Claude Desktop config. No file access.

Only `mcpServers[name]` is ever replaced: other servers and unknown top-level keys are kept.
Bad input (invalid JSON, a non-object, `mcpServers` of the wrong type) is refused, never fixed.
"""

import copy
import json
from collections.abc import Mapping
from typing import Any

from feedhelm_mcp.setup.core.model import MergeOutcome


def parse_desktop_config(raw: bytes) -> tuple[dict[str, Any] | None, MergeOutcome | None]:
    """Return (config, None), or (None, INVALID_JSON). An empty file counts as `{}`."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, MergeOutcome.INVALID_JSON
    if not text.strip():
        return {}, None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None, MergeOutcome.INVALID_JSON
    if not isinstance(data, dict):
        return None, MergeOutcome.INVALID_JSON
    return data, None


def merge_server_entry(
    config: Mapping[str, Any], name: str, entry: Mapping[str, Any]
) -> tuple[dict[str, Any], MergeOutcome]:
    result = copy.deepcopy(dict(config))
    servers = result.get("mcpServers", {})
    if not isinstance(servers, dict):
        return result, MergeOutcome.REFUSED_BAD_SHAPE
    if name in servers and servers[name] == entry:
        return result, MergeOutcome.UNCHANGED
    outcome = MergeOutcome.UPDATED if name in servers else MergeOutcome.ADDED
    servers[name] = copy.deepcopy(dict(entry))
    result["mcpServers"] = servers
    return result, outcome


def render_desktop_config(config: Mapping[str, Any]) -> str:
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"

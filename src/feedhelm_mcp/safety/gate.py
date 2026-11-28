"""Capability gate: disabled write tools are never registered, and re-checked at call time.

Pure functions over specs and settings; no I/O.
"""

from collections.abc import Iterable, Sequence

from feedhelm_mcp.config.capabilities import WriteCapability
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.tools.spec import ToolSpec


def enabled_capabilities(settings: Settings) -> frozenset[WriteCapability]:
    return frozenset(settings.write_capabilities)


def _allowed(spec: ToolSpec, enabled: Iterable[WriteCapability]) -> bool:
    on = set(enabled)
    if spec.read_only:  # a private read (DM bodies) can require a capability too
        return spec.requires_capability is None or spec.requires_capability in on
    return spec.capability is not None and spec.capability in on


def filter_specs(specs: Sequence[ToolSpec], enabled: Iterable[WriteCapability]) -> list[ToolSpec]:
    """Keep reads (those needing a capability only when it is on) and enabled writes, in order."""
    allowed = frozenset(enabled)
    return [spec for spec in specs if _allowed(spec, allowed)]


def assert_no_leaked_writes(specs: Sequence[ToolSpec], enabled: Iterable[WriteCapability]) -> None:
    allowed = frozenset(enabled)
    for spec in specs:
        if not _allowed(spec, allowed):
            raise ValueError(f"{spec.name}: tool of a disabled capability reached the registry")


def capability_enabled(settings: Settings, capability: WriteCapability) -> bool:
    return capability in settings.write_capabilities


def require_capability(settings: Settings, capability: WriteCapability) -> None:
    """Call-time recheck used by write guards; raises a localizable SafetyProblem."""
    if not capability_enabled(settings, capability):
        raise SafetyProblem("write.not_enabled", capability=capability)

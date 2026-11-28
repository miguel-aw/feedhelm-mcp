"""One SafetyContext per server start, shared by the read-tool registry and the write guard so
reads and writes see the same taint clock."""

from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.taint import TaintClock


@dataclass(frozen=True)
class SafetyContext:
    taint: TaintClock
    clock: WallClock
    redactor: Redactor
    state_dir: Path


def build_safety_context(settings: Settings, redactor: Redactor, clock: WallClock) -> SafetyContext:
    del settings  # reserved: per-server limits live in Settings and are read by the guard
    return SafetyContext(taint=TaintClock(), clock=clock, redactor=redactor, state_dir=state_dir())

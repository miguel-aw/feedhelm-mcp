"""The runner's health as one value: install facts from the installer's probe, the rest from the queue.

Pure over its arguments: the caller passes what the installer and the store reported, so this file
never starts a command or opens a database.
"""

from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.scheduling.status import RunnerStatus
from feedhelm_mcp.scheduling.store import ScheduleStore

DARWIN = "darwin"


def _float(value: str | None) -> float | None:
    return None if value is None else float(value)


def build_runner_status(
    *,
    platform: str,
    installed: bool,
    loaded: bool | None,
    program_exists: bool,
    store: ScheduleStore | None,
) -> RunnerStatus:
    return RunnerStatus(
        platform_supported=platform == DARWIN,
        installed=installed,
        loaded=loaded,
        program_exists=program_exists,
        last_tick_at=_float(store.runner_get(RunnerKey.LAST_TICK_AT)) if store else None,
        halted_reason=store.runner_get(RunnerKey.HALTED_REASON) if store else None,
        blocked_until=_float(store.runner_get(RunnerKey.BLOCKED_UNTIL)) if store else None,
    )

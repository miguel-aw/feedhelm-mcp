"""Runner health as one pure value; the probes (plist, launchctl) live in the installer shell."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RunnerStatus:
    platform_supported: bool
    installed: bool
    loaded: bool | None
    program_exists: bool
    last_tick_at: float | None
    halted_reason: str | None
    blocked_until: float | None


def runner_health(status: RunnerStatus, now: float, gap_seconds: int) -> str:
    """The message key that tells the person how the scheduled-post helper is doing."""
    if not status.platform_supported:
        return "sched.runner_not_available_here"
    if not status.installed:
        return "sched.runner_not_installed"
    if status.halted_reason is not None:
        return "sched.runner_halted"
    if status.loaded is False or not status.program_exists:
        return "sched.runner_not_loaded"
    if status.last_tick_at is None or now - status.last_tick_at > gap_seconds:
        return "sched.runner_stale"
    return "sched.runner_ok"

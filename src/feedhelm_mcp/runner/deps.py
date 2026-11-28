"""What one tick needs, as a plain value: settings, the queue, the publish stack and the clock."""

from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.compose import PublishStack
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.runner.replay import ReplayContext
from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.scheduling.model import RUNNER_DIR, TICK_LOCK_NAME
from feedhelm_mcp.scheduling.policy import SchedulePolicy
from feedhelm_mcp.scheduling.store import ScheduleStore


@dataclass(frozen=True)
class TickDeps:
    settings: Settings
    store: ScheduleStore
    stack: PublishStack
    replay: ReplayContext
    clock: WallClock

    @property
    def state_dir(self) -> Path:
        return self.stack.safety.state_dir

    @property
    def tick_lock_path(self) -> Path:
        return self.state_dir / RUNNER_DIR / TICK_LOCK_NAME


def policy_from_settings(settings: Settings) -> SchedulePolicy:
    return SchedulePolicy(
        late_policy=settings.schedule_late_policy,
        grace_minutes=settings.schedule_grace_minutes,
        on_time_seconds=settings.schedule_on_time_seconds,
        max_per_tick=settings.runner_max_per_tick,
        gap_seconds=settings.runner_gap_seconds,
        missed_keep_days=settings.schedule_missed_keep_days,
    )

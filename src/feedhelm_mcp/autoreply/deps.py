"""What the autopilot needs from the outside world, as one plain value.

The shell (the runner tick) builds it; the pure and storage parts never reach for globals. Nothing
here holds comment text.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from feedhelm_mcp.autoreply.model import AiReport
from feedhelm_mcp.autoreply.rules_file import RulesFileResult
from feedhelm_mcp.autoreply.store import AutoreplyStore
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.runner.account import AccountCheck
from feedhelm_mcp.safety.audit import AuditLog
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.services.reader import GraphReader


class AiHook(Protocol):
    """The optional Tier 3 step, supplied by the shell (this package never imports the model side)."""

    async def __call__(
        self,
        deps: "AutoreplyDeps",
        account: Callable[[], Awaitable["AutoreplyDeps | None"]],
        may_send: bool,
    ) -> AiReport: ...


@dataclass(frozen=True)
class AutoreplyDeps:
    settings: Settings
    store: AutoreplyStore
    sched: ScheduleStore  # runner_state: the persisted halt and timed blocks shared with scheduling
    guard: GuardPort  # the real write guard (wrapped per reply by AutoReplyGuard)
    reader: Callable[[], GraphReader]  # GET-only view of the Graph client
    audit: AuditLog
    clock: Callable[[], float]  # wall-clock seconds
    state_dir: Path
    ig_user_id: str
    own_username: str | None = None  # read once per pass from the account check; None = undecidable
    rules_sha: str | None = None
    # Pass inputs, supplied by the runner shell (None where a plan does not need them):
    token_source: str | None = None
    rules_loader: Callable[[], RulesFileResult] | None = None
    account_check: Callable[[], Awaitable[AccountCheck]] | None = None
    ai_hook: AiHook | None = None  # None means Tier 3 does not exist for this pass

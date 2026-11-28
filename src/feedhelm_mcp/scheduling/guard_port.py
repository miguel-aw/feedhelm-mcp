"""ScheduledGuard: the only producer of origin "scheduled".

The runner replays a publish the person approved when they queued it. This adapter wraps the normal
guard and checks, at run time, that the request is exactly the stored content (hash of tool and
arguments) before marking it scheduled and carrying the schedule-time taint. Anything else is
refused and nothing is sent.
"""

from dataclasses import replace

from feedhelm_mcp.safety.guard import ExecuteFn, PreviewFn
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.scheduling.model import ScheduledItem

CONTENT_CHANGED = "sched.content_changed"
CONTINUE_TOOL = "continue_publish"


class ScheduledGuard:
    def __init__(self, inner: GuardPort, item: ScheduledItem) -> None:
        self._inner = inner
        self._item = item

    def _matches(self, req: WriteRequest) -> bool:
        item = self._item
        if req.tool == item.replay_tool:
            return canonical_hash(req.tool, dict(req.args)) == item.payload_hash
        if req.tool == CONTINUE_TOOL:
            return item.job_id is not None and dict(req.args) == {"job_id": item.job_id}
        return False

    async def run(
        self,
        req: WriteRequest,
        *,
        preview: PreviewFn,
        execute: ExecuteFn,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome:
        if not self._matches(req):
            raise SafetyProblem(CONTENT_CHANGED)
        bound = replace(
            req,
            origin="scheduled",
            inherited_untrusted=self._item.after_untrusted_read,
            local=False,
            needs_approval=True,
        )
        return await self._inner.run(
            bound,
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )

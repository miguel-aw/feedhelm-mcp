"""AiSender: the one-method sender a Tier 3 pass receives.

It replays one stored reply through the shared intent-first send path with the AI guard, so the same
at-most-once crash matrix as the rules path applies and nothing but `reply_to_comment` for that
comment and that exact text can ever reach the write guard. Its only public method is `send_reply`.
"""

from feedhelm_mcp.autoreply.ai.guard_port import AutoReplyAiGuard
from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.send import SendOutcome, send_one
from feedhelm_mcp.safety.wiring import GuardPort

SKIPPED: str = "skipped"


class AiSender:
    def __init__(self, deps: AutoreplyDeps) -> None:
        self._deps = deps

    @staticmethod
    def _guard(inner: GuardPort, comment_id: str, digest: str) -> GuardPort:
        return AutoReplyAiGuard(inner, comment_id, digest, send_mode=True)

    async def send_reply(self, comment_id: str, text: str) -> str:
        """Send the stored reply for one comment; the answer is the send outcome code."""
        row = self._deps.store.get(comment_id)
        if row is None:
            return SKIPPED
        outcome: SendOutcome = await send_one(self._deps, row, text, guard_factory=self._guard)
        return outcome.value

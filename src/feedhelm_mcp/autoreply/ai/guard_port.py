"""AutoReplyAiGuard: the only producer of origin "autoreply_ai".

It checks, like the rules guard, that the request is exactly one stored reply (tool, comment id, text
hash, idempotency key) and refuses anything else, so a model's output can reach exactly one write
function: one public reply to one comment. Approval is skipped only when the person typed the second
phrase (send mode); draft mode never reaches a guard at all. Capability, caps, pacing, the write lock
and audit always apply.
"""

from dataclasses import replace

from feedhelm_mcp.autoreply.guard_port import BoundReplyGuard
from feedhelm_mcp.safety.models import WriteRequest
from feedhelm_mcp.safety.wiring import GuardPort


class AutoReplyAiGuard(BoundReplyGuard):
    def __init__(self, inner: GuardPort, comment_id: str, stored_reply_hash: str, *, send_mode: bool) -> None:
        super().__init__(inner, comment_id, stored_reply_hash)
        self._send_mode = send_mode

    def _bind(self, req: WriteRequest) -> WriteRequest:
        return replace(
            req,
            origin="autoreply_ai",
            ai_send_mode=self._send_mode,
            inherited_untrusted=True,
            local=False,
            needs_approval=True,
        )

"""AutoReplyGuard: the only producer of origin "autoreply".

The sender replays one reply that a person-written rule produced and the store recorded. This
adapter wraps the normal guard and checks, at run time, that the request is exactly that reply
(tool, comment id, text hash, idempotency key) before marking it autoreply and tainted. Anything
else is refused and nothing is sent. Approval is skipped only for this origin (the person approved
by writing rules and consenting); capability, caps, pacing, the write lock and audit still apply.
"""

from dataclasses import replace
from typing import Final

from feedhelm_mcp.autoreply.hashing import reply_hash
from feedhelm_mcp.safety.guard import ExecuteFn, PreviewFn
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.wiring import GuardPort

REPLY_TOOL: Final = "reply_to_comment"
WRONG_TOOL: Final = "autoreply.guard.wrong_tool"
WRONG_COMMENT: Final = "autoreply.guard.wrong_comment"
TEXT_CHANGED: Final = "autoreply.guard.text_changed"
BAD_KEY: Final = "autoreply.guard.bad_key"
_ALLOWED_ARGS: Final = frozenset({"comment_id", "text"})


def idempotency_key_for(comment_id: str) -> str:
    return f"autoreply-{comment_id}"


class BoundReplyGuard:
    """Checks that a request is exactly one stored reply, then lets a subclass bind its origin."""

    def __init__(self, inner: GuardPort, comment_id: str, stored_reply_hash: str) -> None:
        self._inner = inner
        self._comment_id = comment_id
        self._hash = stored_reply_hash

    def _bind(self, req: WriteRequest) -> WriteRequest:
        raise NotImplementedError

    def _check(self, req: WriteRequest, key: str | None) -> None:
        if req.tool != REPLY_TOOL or req.capability != "comments":
            raise SafetyProblem(WRONG_TOOL)
        args = dict(req.args)
        if set(args) != _ALLOWED_ARGS or args.get("comment_id") != self._comment_id:
            raise SafetyProblem(WRONG_COMMENT)
        text = args.get("text")
        if not isinstance(text, str) or not text or reply_hash(text) != self._hash:
            raise SafetyProblem(TEXT_CHANGED)
        if key is not None and key != idempotency_key_for(self._comment_id):
            raise SafetyProblem(BAD_KEY)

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
        self._check(req, idempotency_key)
        return await self._inner.run(
            self._bind(req),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key_for(self._comment_id),
        )


class AutoReplyGuard(BoundReplyGuard):
    def _bind(self, req: WriteRequest) -> WriteRequest:
        return replace(req, origin="autoreply", inherited_untrusted=True, local=False, needs_approval=True)

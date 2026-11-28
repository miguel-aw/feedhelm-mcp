"""AutoReplyAiGuard: the only producer of origin autoreply_ai, bound to one stored reply."""

import pytest

from feedhelm_mcp.autoreply.ai.guard_port import AutoReplyAiGuard
from feedhelm_mcp.autoreply.guard_port import idempotency_key_for, reply_hash
from feedhelm_mcp.safety.problems import SafetyProblem
from tests.test_autoreply_guard_port import COMMENT, TEXT, Inner, call, request


def ai_guard(inner: Inner, *, send_mode: bool) -> AutoReplyAiGuard:
    return AutoReplyAiGuard(inner, COMMENT, reply_hash(TEXT), send_mode=send_mode)  # type: ignore[arg-type]


async def test_the_stored_reply_reaches_the_inner_guard_as_autoreply_ai_with_the_send_flag() -> None:
    for send_mode in (True, False):
        inner = Inner()
        await call(ai_guard(inner, send_mode=send_mode), request())  # type: ignore[arg-type]
        [sent] = inner.requests
        assert sent.origin == "autoreply_ai" and sent.ai_send_mode is send_mode
        assert sent.inherited_untrusted is True and sent.local is False and sent.needs_approval is True
        assert inner.flags[0]["idempotency_key"] == idempotency_key_for(COMMENT)


@pytest.mark.parametrize(
    "bad",
    [
        {"tool": "delete_comment"},
        {"tool": "set_comment_hidden"},
        {"comment_id": "18000000999"},
        {"text": TEXT + " changed"},
        {"capability": "messages"},
    ],
)
async def test_anything_but_the_exact_reply_is_refused_and_nothing_reaches_the_guard(
    bad: dict[str, str],
) -> None:
    inner = Inner()
    with pytest.raises(SafetyProblem):
        await call(ai_guard(inner, send_mode=True), request(**bad))  # type: ignore[arg-type]
    assert inner.requests == []


async def test_a_foreign_idempotency_key_is_refused() -> None:
    inner = Inner()
    with pytest.raises(SafetyProblem):
        await call(ai_guard(inner, send_mode=True), request(), key="another-key")  # type: ignore[arg-type]
    assert inner.requests == []

"""AutoReplyGuard: the only producer of origin autoreply, bound to one stored reply (AUTO-03, AUTO-07)."""

from types import SimpleNamespace
from typing import Any

import pytest

from feedhelm_mcp.autoreply.guard_port import AutoReplyGuard, idempotency_key_for, reply_hash
from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.services.comment_reply import post_reply

COMMENT = "18000000100"
TEXT = "Thank you so much!"


class Inner:
    def __init__(self) -> None:
        self.requests: list[WriteRequest] = []
        self.flags: list[dict[str, Any]] = []

    async def run(self, req: WriteRequest, **kw: Any) -> WriteOutcome:
        self.requests.append(req)
        self.flags.append(kw)
        return WriteOutcome(status="done", result_id="r1", message_key="write.done")


def request(
    tool: str = "reply_to_comment", comment_id: str = COMMENT, text: str = TEXT, capability: str = "comments"
) -> WriteRequest:
    return WriteRequest(
        tool=tool,
        capability=capability,  # type: ignore[arg-type]
        args={"comment_id": comment_id, "text": text},
    )


async def call(guard: AutoReplyGuard, req: WriteRequest, key: str | None = None) -> WriteOutcome:
    return await guard.run(
        req,
        preview=None,  # type: ignore[arg-type]
        execute=None,  # type: ignore[arg-type]
        dry_run=False,
        confirm_token=None,
        idempotency_key=key if key is not None else idempotency_key_for(COMMENT),
    )


def guard(inner: Inner) -> AutoReplyGuard:
    return AutoReplyGuard(inner, COMMENT, reply_hash(TEXT))


def test_reply_hash_is_a_stable_sha256_of_the_exact_text() -> None:
    assert len(reply_hash(TEXT)) == 64
    assert reply_hash(TEXT) == reply_hash(TEXT)
    assert reply_hash(TEXT) != reply_hash(TEXT + " ")


def test_idempotency_key_is_derived_from_the_comment_id() -> None:
    assert idempotency_key_for(COMMENT) == f"autoreply-{COMMENT}"


async def test_the_exact_stored_reply_reaches_the_inner_guard_as_autoreply() -> None:
    inner = Inner()
    outcome = await call(guard(inner), request())
    assert outcome.status == "done"
    [sent] = inner.requests
    assert sent.origin == "autoreply" and sent.inherited_untrusted is True and sent.local is False
    assert sent.needs_approval is True
    assert (sent.tool, sent.capability) == ("reply_to_comment", "comments")
    assert inner.flags[0]["idempotency_key"] == f"autoreply-{COMMENT}"


@pytest.mark.parametrize(
    ("req", "key"),
    [
        (request(tool="delete_comment"), "autoreply.guard.wrong_tool"),
        (request(tool="set_comment_hidden"), "autoreply.guard.wrong_tool"),
        (request(comment_id="18000000101"), "autoreply.guard.wrong_comment"),
        (request(text=TEXT + "!"), "autoreply.guard.text_changed"),
        (request(text=""), "autoreply.guard.text_changed"),
    ],
)
async def test_anything_else_is_refused_and_nothing_is_sent(req: WriteRequest, key: str) -> None:
    inner = Inner()
    with pytest.raises(SafetyProblem) as problem:
        await call(guard(inner), req)
    assert problem.value.key == key and inner.requests == []


async def test_missing_or_foreign_arguments_are_refused() -> None:
    inner = Inner()
    bad = WriteRequest(tool="reply_to_comment", capability="comments", args={"text": TEXT})
    with pytest.raises(SafetyProblem):
        await call(guard(inner), bad)
    extra = WriteRequest(
        tool="reply_to_comment",
        capability="comments",
        args={"comment_id": COMMENT, "text": TEXT, "hide": True},
    )
    with pytest.raises(SafetyProblem):
        await call(guard(inner), extra)
    assert inner.requests == []


async def test_a_foreign_idempotency_key_is_refused() -> None:
    inner = Inner()
    with pytest.raises(SafetyProblem) as problem:
        await call(guard(inner), request(), key="something-else")
    assert problem.value.key == "autoreply.guard.bad_key" and inner.requests == []


async def test_a_missing_key_is_filled_in_from_the_comment_id() -> None:
    inner = Inner()
    await guard(inner).run(
        request(),
        preview=None,  # type: ignore[arg-type]
        execute=None,  # type: ignore[arg-type]
        dry_run=False,
        confirm_token=None,
        idempotency_key=None,
    )
    assert inner.flags[0]["idempotency_key"] == f"autoreply-{COMMENT}"


def test_refusal_keys_have_both_languages() -> None:
    for key in ("wrong_tool", "wrong_comment", "text_changed", "bad_key"):
        entry = MESSAGES[f"autoreply.guard.{key}"]
        assert entry["en"] and entry["pt-BR"] and entry["en"] != entry["pt-BR"]  # type: ignore[index]


class Writer:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.calls: list[tuple[Any, ...]] = []

    async def post(self, *segments: str, data: Any = None, account_key: str = "default") -> Any:
        self.calls.append((segments, data, account_key))
        return SimpleNamespace(data=self.data)


async def test_post_reply_sends_one_message_and_returns_the_new_id() -> None:
    writer = Writer({"id": 17900000009})
    assert await post_reply(writer, COMMENT, TEXT, "99") == "17900000009"  # type: ignore[arg-type]
    assert writer.calls == [((COMMENT, "replies"), {"message": TEXT}, "99")]


@pytest.mark.parametrize("data", [{}, {"id": ""}, {"id": None}, {"id": ["x"]}])
async def test_post_reply_without_an_id_is_ambiguous(data: dict[str, Any]) -> None:
    with pytest.raises(AmbiguousWriteError):
        await post_reply(Writer(data), COMMENT, TEXT, "99")  # type: ignore[arg-type]

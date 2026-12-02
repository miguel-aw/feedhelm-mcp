"""WriteGuard core: gating, hashing, dry-run, idempotency, auto and confirm approval, audit."""

import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import ErrorKind, GraphError, GraphTransportError
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AuditEntry, AuditLog
from feedhelm_mcp.safety.caps import CapPolicy, check_caps
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph, make_reader, make_writer
from feedhelm_mcp.safety.guard import WriteGuard
from feedhelm_mcp.safety.idempotency import IdempotencyStore
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.pending import PendingStore
from feedhelm_mcp.safety.problems import RefusedBeforeSend, SafetyProblem
from feedhelm_mcp.safety.store import open_db
from feedhelm_mcp.safety.taint import TaintClock
from feedhelm_mcp.safety.tokens_issue import issue
from tests.fakes.clock import FakeWallClock
from tests.fakes.relaxed import RELAXED

TTL = 600
WINDOW = 3600
ARGS: dict[str, Any] = {"media_id": "17900000001", "text": "hello there"}


class FakeClient:
    def __init__(self) -> None:
        self.gets = 0
        self.posts: list[Any] = []

    async def get(self, *segments: str, params: Any = None, account_key: str = "default") -> str:
        self.gets += 1
        return "got"

    async def post(self, *segments: str, data: Any = None, account_key: str = "default") -> str:
        self.posts.append((segments, data))
        return "posted"


@dataclass
class Ctx:
    guard: WriteGuard
    audit: AuditLog
    pending: PendingStore
    idem: IdempotencyStore
    db: sqlite3.Connection
    clock: FakeWallClock
    client: FakeClient
    readers: list[ReadOnlyGraph] = field(default_factory=list)
    writers: list[GraphWriter] = field(default_factory=list)
    executed: list[int] = field(default_factory=list)


def make(
    tmp_path: Path,
    mode: str = "auto",
    capabilities: tuple[str, ...] = ("comments",),
    redactor: Redactor | None = None,
    taint: TaintClock | None = None,
    limits: dict[str, Any] | None = None,
) -> Ctx:
    clock = FakeWallClock()
    settings = Settings(
        approval_mode=mode,  # type: ignore[arg-type]
        write_capabilities=list(capabilities),  # type: ignore[arg-type]
        approval_ttl_seconds=TTL,
        idempotency_window_seconds=WINDOW,
        **{**RELAXED, **(limits or {})},
    )
    rd = redactor or Redactor()
    db = open_db(tmp_path / "state" / "safety.db")
    audit = AuditLog(
        tmp_path / "state" / "audit-log.jsonl", max_bytes=1_000_000, keep_files=5, redactor=rd, clock=clock
    )
    pending = PendingStore(db, clock, TTL, redactor=rd)
    idem = IdempotencyStore(db, clock, WINDOW)
    client = FakeClient()
    ctx = Ctx(None, audit, pending, idem, db, clock, client)  # type: ignore[arg-type]

    def reader_factory() -> ReadOnlyGraph:
        reader = make_reader(client)  # type: ignore[arg-type]
        ctx.readers.append(reader)
        return reader

    def writer_factory() -> GraphWriter:
        writer = make_writer(client)  # type: ignore[arg-type]
        ctx.writers.append(writer)
        return writer

    ctx.guard = WriteGuard(
        settings, audit, pending, idem, clock, reader_factory, writer_factory, db=db, taint=taint
    )
    return ctx


def req(
    tool: str = "demo_reply", args: dict[str, Any] | None = None, capability: str = "comments"
) -> WriteRequest:
    return WriteRequest(tool=tool, capability=capability, args=args if args is not None else dict(ARGS))  # type: ignore[arg-type]


async def preview_fn(reader: ReadOnlyGraph) -> Preview:
    await reader.get("17900000001")
    return Preview(summary_key="write.dry_run", fields={"text": "hello there"}, would_change=True)


def execute_fn(
    ctx: Ctx, result: str = "9001", exc: BaseException | None = None
) -> Callable[[GraphWriter], Awaitable[str]]:
    async def execute(writer: GraphWriter) -> str:
        ctx.executed.append(1)
        if exc is not None:
            raise exc
        await writer.post("17900000001", "replies", data={"message": "hello there"})
        return result

    return execute


async def run(
    ctx: Ctx,
    request: WriteRequest | None = None,
    *,
    dry_run: bool = False,
    token: str | None = None,
    key: str | None = None,
    result: str = "9001",
    exc: BaseException | None = None,
) -> WriteOutcome:
    return await ctx.guard.run(
        request or req(),
        preview=preview_fn,
        execute=execute_fn(ctx, result, exc),
        dry_run=dry_run,
        confirm_token=token,
        idempotency_key=key,
    )


def events(ctx: Ctx) -> list[AuditEntry]:
    return list(reversed(ctx.audit.read_recent(50)))


# ---- gating, hashing, dry-run, idempotency -------------------------------------------------


async def test_disabled_capability_stops_before_anything(tmp_path: Path) -> None:
    ctx = make(tmp_path, capabilities=())
    with pytest.raises(SafetyProblem) as problem:
        await run(ctx)
    assert problem.value.key == "write.not_enabled"
    assert ctx.readers == [] and ctx.writers == [] and ctx.executed == []
    assert events(ctx) == [] and ctx.pending.list_open() == []


async def test_other_capability_enabled_is_still_refused(tmp_path: Path) -> None:
    ctx = make(tmp_path, capabilities=("publish",))
    with pytest.raises(SafetyProblem, match=r"write\.not_enabled"):
        await run(ctx)


@pytest.mark.parametrize("mode", ["auto", "confirm"])
async def test_dry_run_reads_only_and_audits(tmp_path: Path, mode: str) -> None:
    ctx = make(tmp_path, mode=mode)
    outcome = await run(ctx, dry_run=True)
    assert outcome.status == "dry_run" and outcome.preview is not None and outcome.preview.would_change
    assert len(ctx.readers) == 1 and isinstance(ctx.readers[0], ReadOnlyGraph)
    assert ctx.writers == [] and ctx.executed == [] and ctx.client.posts == []
    assert ctx.client.gets == 1
    assert [e.event for e in events(ctx)] == ["dry_run"]
    assert ctx.pending.list_open() == []


async def test_hash_ignores_key_order_and_control_keys(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    await run(
        ctx,
        req(args={"text": "hello there", "media_id": "17900000001"}),
        dry_run=True,
        key="key-00001",
        token="x" * 22,
    )
    await run(ctx, req(args=dict(ARGS)), dry_run=True)
    hashes = {e.payload_hash for e in events(ctx)}
    assert hashes == {canonical_hash("demo_reply", ARGS)}


def _seed_idem(
    ctx: Ctx,
    key: str,
    state: str | None,
    result_id: str | None = None,
    tool: str = "demo_reply",
    h: str | None = None,
) -> None:
    ctx.idem.begin(key, tool, h or canonical_hash("demo_reply", ARGS))
    if state:
        ctx.idem.finish(key, state, result_id)  # type: ignore[arg-type]


async def test_same_key_same_payload_returns_prior_result_without_calling(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    _seed_idem(ctx, "key-00001", "done", "777")
    outcome = await run(ctx, key="key-00001")
    assert outcome.status == "duplicate" and outcome.result_id == "777"
    assert ctx.executed == [] and ctx.writers == []


async def test_same_key_different_payload_is_rejected(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    _seed_idem(ctx, "key-00001", "done", "777", h="f" * 64)
    with pytest.raises(SafetyProblem) as problem:
        await run(ctx, key="key-00001")
    assert problem.value.key == "write.key_mismatch" and ctx.executed == []


async def test_in_flight_and_stale_started_say_check_instagram_and_never_execute(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    _seed_idem(ctx, "key-00001", None)
    inflight = await run(ctx, key="key-00001")
    assert inflight.status == "duplicate" and inflight.result_id is None
    assert inflight.message_key == "write.outcome_unknown"
    ctx.clock.advance(WINDOW + 1)
    stale = await run(ctx, key="key-00001")
    assert stale.message_key == "write.outcome_unknown" and ctx.executed == [] and ctx.writers == []
    for outcome in (inflight, stale):
        assert "retry" not in outcome.message_key


# ---- auto and confirm approval ---------------------------------------------------------------


async def test_auto_executes_once_without_any_token(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="auto")
    outcome = await run(ctx, token="not-consulted-token-value")
    assert outcome.status == "done" and outcome.result_id == "9001"
    assert ctx.executed == [1] and len(ctx.client.posts) == 1
    log = events(ctx)
    assert [e.event for e in log] == ["started", "done"] and log[-1].result_id == "9001"
    assert ctx.pending.list_open() == []


async def test_confirm_without_token_queues_pending_and_posts_nothing(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx)
    assert outcome.status == "approval_required" and outcome.pending_id is not None
    assert len(outcome.pending_id) == 8 and outcome.message_key == "write.approval_required"
    assert outcome.preview is not None and ctx.writers == [] and ctx.executed == []
    row = ctx.pending.get(outcome.pending_id)
    assert row is not None and row.payload == ARGS and row.payload_hash == canonical_hash("demo_reply", ARGS)
    assert [e.event for e in events(ctx)] == ["rejected"]
    assert outcome.message_fields == {"pending_id": outcome.pending_id}


async def test_confirm_with_valid_token_executes_once_then_replay_is_rejected(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    pending = (await run(ctx)).pending_id
    assert pending
    token = issue(ctx.db, ctx.clock, pending, TTL)
    outcome = await run(ctx, token=token)
    assert outcome.status == "done" and ctx.executed == [1]
    with pytest.raises(SafetyProblem) as replay:
        await run(ctx, token=token)
    assert replay.value.key == "write.token_used" and ctx.executed == [1]
    assert "started" in [e.event for e in events(ctx)]


async def test_changed_args_and_other_tool_are_rejected(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    pending = (await run(ctx)).pending_id
    assert pending
    token = issue(ctx.db, ctx.clock, pending, TTL)
    with pytest.raises(SafetyProblem) as changed:
        await run(ctx, req(args={**ARGS, "text": "something else"}), token=token)
    assert changed.value.key == "write.token_changed"
    with pytest.raises(SafetyProblem) as other:
        await run(ctx, req(tool="demo_other"), token=token)
    assert other.value.key == "write.token_changed"
    assert ctx.executed == [] and ctx.writers == []
    assert (await run(ctx, token=token)).status == "done"  # the right call still works once


async def test_expired_garbage_and_copied_fake_tokens_are_rejected(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    pending = (await run(ctx)).pending_id
    assert pending
    token = issue(ctx.db, ctx.clock, pending, TTL)
    for bad in ("garbage", "Zm9vYmFyYmF6cXV4MTIzNA", pending):
        with pytest.raises(SafetyProblem) as unknown:
            await run(ctx, token=bad)
        assert unknown.value.key == "write.token_unknown"
    ctx.clock.advance(TTL + 1)
    with pytest.raises(SafetyProblem) as expired:
        await run(ctx, token=token)
    assert expired.value.key == "write.token_expired"
    assert ctx.executed == [] and ctx.writers == []


async def test_unknown_outcome_is_audited_and_never_retried(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    with pytest.raises(SafetyProblem) as unknown:
        await run(
            ctx, key="key-00001", exc=GraphTransportError(type_name="ReadTimeout", outcome_unknown=True)
        )
    assert unknown.value.key == "write.outcome_unknown" and ctx.executed == [1]
    assert [e.event for e in events(ctx)] == ["started", "unknown"]
    again = await run(ctx, key="key-00001")  # same key: no second attempt
    assert again.status == "duplicate" and ctx.executed == [1]


async def test_api_error_is_audited_failed_with_kind(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    error = GraphError(
        kind=ErrorKind.INVALID_REQUEST, hint_key="fix.invalid_request", code=100, meta_message="secret words"
    )
    with pytest.raises(GraphError):
        await run(ctx, exc=error)
    log = events(ctx)
    assert [e.event for e in log] == ["started", "failed"] and log[-1].error_kind == "invalid_request"
    assert ctx.executed == [1]


async def test_failed_key_can_be_used_again(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    error = GraphError(kind=ErrorKind.INVALID_REQUEST, hint_key="fix.invalid_request", code=100)
    with pytest.raises(GraphError):
        await run(ctx, key="key-00001", exc=error)
    assert (await run(ctx, key="key-00001")).status == "done"
    assert (await run(ctx, key="key-00001")).status == "duplicate"


async def test_token_never_appears_in_outcome_or_audit(tmp_path: Path, canary: str) -> None:
    ctx = make(tmp_path, mode="confirm")
    pending = (await run(ctx)).pending_id
    assert pending
    token = issue(ctx.db, ctx.clock, pending, TTL)
    outcome = await run(ctx, token=token)
    assert token not in outcome.model_dump_json()
    assert token not in ctx.audit.path.read_text()
    leaky = req(args={**ARGS, "confirm_token": canary + "-tok", "note": "x"})
    await run(ctx, leaky, dry_run=True)
    assert canary not in ctx.audit.path.read_text()


def test_guard_never_imports_the_issuer() -> None:
    import feedhelm_mcp.safety.guard as guard_module

    assert "tokens_issue" not in Path(guard_module.__file__).read_text()


# ---- 07-03: refused before send, preview taint ---------------------------------------------


async def test_refused_before_send_is_failed_not_unknown_and_counts_once(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    refusal = RefusedBeforeSend("engage.dm_window_closed")
    with pytest.raises(RefusedBeforeSend) as raised:
        await run(ctx, key="key-00001", exc=refusal)
    assert raised.value is refusal
    log = events(ctx)
    assert [e.event for e in log] == ["started", "failed"]
    assert log[-1].error_kind == "refused_before_send"
    assert (await run(ctx, key="key-00001")).status == "done"  # key stays reusable
    now = ctx.clock.now()
    one_attempt = CapPolicy(per_hour=2, per_day=40, burst_max=5, burst_window_seconds=60)
    assert check_caps(ctx.audit, one_attempt, now).allowed is False  # started x2 (refusal + retry)
    assert check_caps(ctx.audit, CapPolicy(3, 40, 5, 60), now).allowed is True


async def test_refused_before_send_counts_exactly_one_started(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    with pytest.raises(RefusedBeforeSend):
        await run(ctx, exc=RefusedBeforeSend("engage.dm_window_closed"))
    now = ctx.clock.now()
    assert check_caps(ctx.audit, CapPolicy(2, 40, 5, 60), now).allowed is True
    assert check_caps(ctx.audit, CapPolicy(1, 40, 5, 60), now).allowed is False


async def test_refused_before_send_does_not_start_a_pacer_cooldown(tmp_path: Path) -> None:
    from feedhelm_mcp.safety.write_pacer import WritePacer

    pacer = WritePacer(0)
    pacer.record_failure(RefusedBeforeSend("engage.dm_window_closed"))
    await pacer.acquire()


def _preview_with(untrusted: bool) -> Callable[[ReadOnlyGraph], Awaitable[Preview]]:
    async def preview(reader: ReadOnlyGraph) -> Preview:
        return Preview(summary_key="write.dry_run", fields={"text": "x"}, carries_untrusted=untrusted)

    return preview


async def _dry(ctx: Ctx, untrusted: bool) -> WriteOutcome:
    return await ctx.guard.run(
        req(),
        preview=_preview_with(untrusted),
        execute=execute_fn(ctx),
        dry_run=True,
        confirm_token=None,
        idempotency_key=None,
    )


def test_preview_default_does_not_carry_untrusted() -> None:
    assert Preview(summary_key="write.dry_run").carries_untrusted is False


async def test_dry_run_with_remote_text_taints_the_next_write(tmp_path: Path) -> None:
    taint = TaintClock()
    ctx = make(tmp_path, taint=taint)
    await _dry(ctx, True)
    await run(ctx)
    assert [e.after_untrusted_read for e in events(ctx) if e.event == "started"] == [True]
    ctx.clock.advance(100000)
    await run(ctx)
    assert [e.after_untrusted_read for e in events(ctx) if e.event == "started"][-1] is False


async def test_dry_run_without_remote_text_leaves_taint_alone(tmp_path: Path) -> None:
    taint = TaintClock()
    ctx = make(tmp_path, taint=taint)
    await _dry(ctx, False)
    await run(ctx)
    assert [e.after_untrusted_read for e in events(ctx)] == [False, False, False]


async def test_confirm_mode_queue_preview_with_remote_text_taints(tmp_path: Path) -> None:
    taint = TaintClock()
    ctx = make(tmp_path, mode="confirm", taint=taint)
    outcome = await ctx.guard.run(
        req(),
        preview=_preview_with(True),
        execute=execute_fn(ctx),
        dry_run=False,
        confirm_token=None,
        idempotency_key=None,
    )
    assert outcome.status == "approval_required"
    assert taint.recent(ctx.clock.now(), 120) is True

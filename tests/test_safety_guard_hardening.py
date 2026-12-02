"""Guard hardening: caps before consume, fail-closed started audit, pacing blocks, unknown outcome."""

from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import (
    AccountLockedError,
    ErrorKind,
    GraphError,
    GraphTransportError,
    RateLimitedError,
)
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety import audit as audit_module
from feedhelm_mcp.safety.audit import AuditEntry, AuditLog, AuditWriteError
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph, make_reader, make_writer
from feedhelm_mcp.safety.guard import WriteGuard
from feedhelm_mcp.safety.idempotency import IdempotencyStore
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.pending import PendingStore
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.store import open_db
from feedhelm_mcp.safety.tokens_issue import issue
from feedhelm_mcp.safety.write_pacer import WriteBlocked, WritePacer
from tests.fakes.clock import FakeClock, FakeWallClock
from tests.fakes.relaxed import RELAXED

ARGS: dict[str, Any] = {"media_id": "17900000001", "text": "hello there"}


class Client:
    def __init__(self) -> None:
        self.posts = 0

    async def get(self, *segments: str, params: Any = None, account_key: str = "default") -> str:
        return "got"

    async def post(self, *segments: str, data: Any = None, account_key: str = "default") -> str:
        self.posts += 1
        return "posted"


class Rig:
    def __init__(self, tmp_path: Path, mode: str = "auto", **limits: Any) -> None:
        self.clock = FakeWallClock()
        self.mono = FakeClock()
        self.settings = Settings(
            approval_mode=mode,  # type: ignore[arg-type]
            write_capabilities=["comments"],  # type: ignore[list-item]
            **{**RELAXED, **limits},
        )
        self.tmp_path = tmp_path
        self.rd = Redactor()
        self.db = open_db(tmp_path / "state" / "safety.db")
        self.client = Client()
        self.executed = 0
        self.pacer = WritePacer(0, clock=self.mono.now, sleep=self.mono.sleep)
        self.guard = self.new_guard()

    @property
    def audit(self) -> AuditLog:
        return AuditLog(
            self.tmp_path / "state" / "audit-log.jsonl",
            max_bytes=1_000_000,
            keep_files=5,
            redactor=self.rd,
            clock=self.clock,
        )

    def new_guard(self) -> WriteGuard:
        return WriteGuard(
            self.settings,
            self.audit,
            PendingStore(self.db, self.clock, 600, redactor=self.rd),
            IdempotencyStore(self.db, self.clock, 3600),
            self.clock,
            lambda: make_reader(self.client),  # type: ignore[arg-type]
            lambda: make_writer(self.client),  # type: ignore[arg-type]
            db=self.db,
            pacer=self.pacer,
        )

    async def run(
        self,
        *,
        args: dict[str, Any] | None = None,
        token: str | None = None,
        exc: BaseException | None = None,
        guard: WriteGuard | None = None,
        dry_run: bool = False,
    ) -> WriteOutcome:
        async def preview(reader: ReadOnlyGraph) -> Preview:
            return Preview(summary_key="write.dry_run")

        async def execute(writer: GraphWriter) -> str:
            self.executed += 1
            if exc is not None:
                raise exc
            await writer.post("17900000001", "replies", data={"message": "x"})
            return "9001"

        return await (guard or self.guard).run(
            WriteRequest(tool="demo_reply", capability="comments", args=args or dict(ARGS)),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=token,
            idempotency_key=None,
        )

    async def token(self) -> str:
        pending = (await self.run()).pending_id
        assert pending is not None
        return issue(self.db, self.clock, pending, 600)

    def entries(self) -> list[AuditEntry]:
        return list(reversed(self.audit.read_recent(100)))


async def test_burst_cap_rejects_third_and_survives_new_guard(tmp_path: Path) -> None:
    rig = Rig(tmp_path, write_burst_max=2)
    await rig.run()
    await rig.run()
    with pytest.raises(SafetyProblem) as problem:
        await rig.run()
    assert problem.value.key == "write.cap_reached" and problem.value.fields["minutes"] >= 1
    assert rig.executed == 2 and rig.client.posts == 2
    assert [e.event for e in rig.entries()].count("rejected") == 1
    assert rig.entries()[-1].error_kind == "cap_burst"
    with pytest.raises(SafetyProblem, match=r"write\.cap_reached"):
        await rig.run(guard=rig.new_guard())  # restart: counts come from the audit file
    assert rig.executed == 2


@pytest.mark.parametrize(
    ("limit", "kind"), [("write_cap_per_hour", "cap_hour"), ("write_cap_per_day", "cap_day")]
)
async def test_hour_and_day_caps(tmp_path: Path, limit: str, kind: str) -> None:
    rig = Rig(tmp_path, **{limit: 1})
    await rig.run()
    rig.clock.advance(120)  # outside the burst window, inside hour and day
    with pytest.raises(SafetyProblem, match=r"write\.cap_reached"):
        await rig.run()
    assert rig.entries()[-1].error_kind == kind


async def test_cap_rejection_does_not_consume_a_valid_token(tmp_path: Path) -> None:
    rig = Rig(tmp_path, mode="confirm", write_burst_max=1)
    token = await rig.token()
    await rig.run(token=token)  # uses the one burst slot
    token2 = await rig.token()
    with pytest.raises(SafetyProblem, match=r"write\.cap_reached"):
        await rig.run(token=token2)
    rig.clock.advance(120)
    done = await rig.run(token=token2)  # still valid: it was not spent by the rejected call
    assert done.status == "done"


async def test_dry_run_and_rejections_do_not_consume_budget(tmp_path: Path) -> None:
    rig = Rig(tmp_path, mode="confirm", write_burst_max=1)
    for _ in range(3):
        await rig.run(dry_run=True)
    await rig.run()  # approval_required (rejected entry, not counted)
    with pytest.raises(SafetyProblem):
        await rig.run(token="z" * 22)  # unknown token (rejected, not counted)
    assert (await rig.run(token=await rig.token())).status == "done"


async def test_audit_failure_on_started_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(tmp_path)

    def boom(self: AuditLog, entry: AuditEntry) -> None:
        raise AuditWriteError("nope")

    monkeypatch.setattr(audit_module.AuditLog, "append", boom)
    with pytest.raises(SafetyProblem) as problem:
        await rig.run()
    assert problem.value.key == "write.audit_unavailable"
    assert rig.executed == 0 and rig.client.posts == 0


async def test_lock_blocks_next_call_without_executing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    lock = AccountLockedError(kind=ErrorKind.ACCOUNT_LOCKED, hint_key="h")
    with pytest.raises(GraphError):
        await rig.run(exc=lock)
    assert rig.entries()[-1].event == "failed"
    with pytest.raises(WriteBlocked) as blocked:
        await rig.run()
    assert blocked.value.key == "write.blocked_account_lock"
    assert rig.executed == 1


async def test_rate_limit_blocks_with_minutes(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(GraphError):
        await rig.run(exc=RateLimitedError(kind=ErrorKind.RATE_LIMITED, hint_key="h", retry_after_minutes=7))
    with pytest.raises(SafetyProblem) as blocked:
        await rig.run()
    assert blocked.value.key == "write.blocked_rate_limit" and blocked.value.fields["minutes"] == 7
    assert rig.executed == 1


async def test_unknown_outcome_is_audited_unknown_and_never_retried(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(SafetyProblem) as problem:
        await rig.run(exc=GraphTransportError(type_name="ReadTimeout", outcome_unknown=True))
    assert problem.value.key == "write.outcome_unknown"
    assert rig.executed == 1
    assert rig.entries()[-1].event == "unknown"

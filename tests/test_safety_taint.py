"""Taint clock: a forensic signal that a write followed an untrusted read. Never a block."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import respx

from feedhelm_mcp.config.settings import Settings, load_settings
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AuditLog
from feedhelm_mcp.safety.context import SafetyContext, build_safety_context
from feedhelm_mcp.safety.guard import WriteGuard
from feedhelm_mcp.safety.idempotency import IdempotencyStore
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.pending import PendingStore
from feedhelm_mcp.safety.store import open_db
from feedhelm_mcp.safety.taint import TaintClock
from feedhelm_mcp.tools.comments import comments_specs
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeWallClock
from tests.fakes.graph_fixtures import comment_payload, comments_page_payload
from tests.fakes.relaxed import RELAXED
from tests.mcp_harness import call_tool, list_tools

WINDOW = 120
COMMENTS = "/v27.0/17900000001/comments"


def test_taint_window_semantics() -> None:
    clock = FakeWallClock()
    taint = TaintClock()
    assert taint.recent(clock.now(), WINDOW) is False
    taint.mark_untrusted_read(clock.now())
    clock.advance(WINDOW - 1)
    assert taint.recent(clock.now(), WINDOW) is True
    clock.advance(2)
    assert taint.recent(clock.now(), WINDOW) is False


def _server(rt: ReadRuntime, redactor: Redactor, safety: SafetyContext) -> Any:
    specs = build_read_specs(rt, load_settings(), "0.1.0", safety=safety)
    return build_server(
        specs,
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _ctx(redactor: Redactor, clock: FakeWallClock) -> SafetyContext:
    return build_safety_context(Settings(), redactor, clock)


async def test_untrusted_tool_marks_clock_and_status_does_not(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    clock = FakeWallClock()
    safety = _ctx(graph_redactor, clock)
    server = _server(read_runtime, graph_redactor, safety)
    await call_tool(server, "server_status")
    assert safety.taint.recent(clock.now(), WINDOW) is False
    fake_graph.get(COMMENTS).respond(200, json=comments_page_payload([comment_payload()]))
    await call_tool(server, "list_comments", {"media_id": "17900000001"})
    assert safety.taint.recent(clock.now(), WINDOW) is True


async def test_failed_untrusted_read_does_not_mark(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    clock = FakeWallClock()
    safety = _ctx(graph_redactor, clock)
    fake_graph.get(COMMENTS).respond(500, json={"error": {"message": "x", "code": 2}})
    await call_tool(
        _server(read_runtime, graph_redactor, safety), "list_comments", {"media_id": "17900000001"}
    )
    assert safety.taint.recent(clock.now(), WINDOW) is False


async def test_wrapping_leaves_the_schema_unchanged(
    read_runtime: ReadRuntime, graph_redactor: Redactor
) -> None:
    plain = build_server(
        comments_specs(read_runtime),
        graph_redactor,
        version="0.1.0",
        lifespan=read_runtime.session,
        error_text=make_error_text(read_runtime.lang, read_runtime.settings.graph_host),
    )
    wrapped = _server(read_runtime, graph_redactor, _ctx(graph_redactor, FakeWallClock()))
    before = {t.name: t.input_schema for t in await list_tools(plain)}
    after = {t.name: t.input_schema for t in await list_tools(wrapped)}
    for name in before:
        assert after[name] == before[name]


def test_default_safety_context_is_private_and_optional(read_runtime: ReadRuntime) -> None:
    assert build_read_specs(read_runtime, load_settings(), "0.1.0")  # the old 3-arg call still works


def _guard(tmp_path: Path, safety: SafetyContext, clock: FakeWallClock) -> tuple[WriteGuard, AuditLog]:
    from feedhelm_mcp.safety.facade import make_reader, make_writer

    class Client:
        async def get(self, *s: str, params: Any = None, account_key: str = "default") -> str:
            return "g"

        async def post(self, *s: str, data: Any = None, account_key: str = "default") -> str:
            return "p"

    settings = Settings(write_capabilities=["comments"], **RELAXED)  # type: ignore[list-item]
    rd = safety.redactor
    db = open_db(tmp_path / "state" / "safety.db")
    audit = AuditLog(
        tmp_path / "state" / "audit-log.jsonl", max_bytes=1_000_000, keep_files=5, redactor=rd, clock=clock
    )
    guard = WriteGuard(
        settings,
        audit,
        PendingStore(db, clock, 600, redactor=rd),
        IdempotencyStore(db, clock, 3600),
        clock,
        lambda: make_reader(Client()),  # type: ignore[arg-type]
        lambda: make_writer(Client()),  # type: ignore[arg-type]
        db=db,
        taint=safety.taint,
    )
    return guard, audit


async def _write(guard: WriteGuard, n: int) -> None:
    async def preview(_: Any) -> Preview:
        return Preview(summary_key="write.dry_run")

    async def execute(_: Any) -> str:
        return "1"

    await guard.run(
        WriteRequest(tool="demo_reply", capability="comments", args={"n": n}),
        preview=preview,
        execute=execute,
        dry_run=False,
        confirm_token=None,
        idempotency_key=None,
    )


async def test_guard_flags_writes_inside_window_only(tmp_path: Path, graph_redactor: Redactor) -> None:
    clock = FakeWallClock()
    safety = _ctx(graph_redactor, clock)
    guard, audit = _guard(tmp_path, safety, clock)
    await _write(guard, 0)  # nothing read yet
    safety.taint.mark_untrusted_read(clock.now())
    clock.advance(10)
    await _write(guard, 1)  # inside the window
    clock.advance(timedelta(seconds=WINDOW).total_seconds() + 5)
    await _write(guard, 2)  # outside the window
    started = [e for e in reversed(audit.read_recent(50)) if e.event in ("started", "done")]
    assert [e.after_untrusted_read for e in started] == [False, False, True, True, False, False]


async def test_guard_with_a_different_context_does_not_see_marks(
    tmp_path: Path, graph_redactor: Redactor
) -> None:
    clock = FakeWallClock()
    reads, other = _ctx(graph_redactor, clock), _ctx(graph_redactor, clock)
    reads.taint.mark_untrusted_read(clock.now())
    guard, audit = _guard(tmp_path, other, clock)
    await _write(guard, 0)
    assert all(e.after_untrusted_read is False for e in audit.read_recent(10))
    guard2, audit2 = _guard(tmp_path / "second", reads, clock)
    await _write(guard2, 0)
    assert all(e.after_untrusted_read is True for e in audit2.read_recent(10))

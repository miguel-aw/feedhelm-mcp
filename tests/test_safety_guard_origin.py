"""Guard branches for scheduled and local writes (Phase 8); interactive behaviour is unchanged."""

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.safety.models import WriteRequest
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.taint import TaintClock
from tests.test_safety_guard import ARGS, events, make, req, run

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "feedhelm_mcp"


def local_req() -> WriteRequest:
    return replace(req(), local=True)


async def test_request_defaults_are_interactive() -> None:
    r = req()
    assert (r.origin, r.inherited_untrusted, r.local, r.needs_approval) == ("interactive", False, False, True)


async def test_audit_lines_carry_origin_and_remote(tmp_path: Path) -> None:
    ctx = make(tmp_path)
    await run(ctx)
    assert {(e.origin, e.remote) for e in events(ctx)} == {("interactive", True)}
    ctx2 = make(tmp_path / "two")
    await run(ctx2, local_req())
    assert {(e.origin, e.remote) for e in events(ctx2)} == {("interactive", False)}


async def test_local_writes_skip_caps_and_pacer(tmp_path: Path) -> None:
    ctx = make(tmp_path, limits={"write_burst_max": 2})
    for i in range(12):  # well past the burst cap of 2
        await run(ctx, replace(req(args={**ARGS, "n": i}), local=True))
    assert len(ctx.executed) == 12
    # and they do not starve a real write afterwards
    await run(ctx, req(args={**ARGS, "n": "remote"}))
    assert len(ctx.executed) == 13


async def test_remote_writes_still_hit_the_burst_cap(tmp_path: Path) -> None:
    ctx = make(tmp_path, limits={"write_burst_max": 5})
    with pytest.raises(SafetyProblem) as problem:
        for i in range(6):
            await run(ctx, req(args={**ARGS, "n": i}))
    assert problem.value.key == "write.cap_reached"


async def test_local_writes_are_still_capability_gated(tmp_path: Path) -> None:
    ctx = make(tmp_path, capabilities=())
    with pytest.raises(SafetyProblem) as problem:
        await run(ctx, local_req())
    assert problem.value.key == "write.not_enabled" and ctx.executed == []


async def test_scheduled_origin_runs_in_confirm_mode_without_a_token(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx, replace(req(), origin="scheduled"))
    assert outcome.status == "done" and ctx.executed == [1]
    assert {e.origin for e in events(ctx)} == {"scheduled"}
    assert ctx.pending.list_open() == []


async def test_interactive_origin_in_confirm_mode_still_needs_approval(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx)
    assert outcome.status == "approval_required" and ctx.executed == []


async def test_scheduled_origin_still_respects_caps(tmp_path: Path) -> None:
    ctx = make(tmp_path, limits={"write_burst_max": 5})
    with pytest.raises(SafetyProblem) as problem:
        for i in range(6):
            await run(ctx, replace(req(args={**ARGS, "n": i}), origin="scheduled"))
    assert problem.value.key == "write.cap_reached"


async def test_inherited_taint_marks_audit_even_with_an_empty_clock(tmp_path: Path) -> None:
    ctx = make(tmp_path, taint=TaintClock())
    await run(ctx, replace(req(), origin="scheduled", inherited_untrusted=True))
    started_done = [e for e in events(ctx) if e.event in ("started", "done")]
    assert started_done and all(e.after_untrusted_read for e in started_done)
    ctx2 = make(tmp_path / "two", taint=TaintClock())
    await run(ctx2, replace(req(), origin="scheduled"))
    assert all(e.after_untrusted_read is False for e in events(ctx2))


async def test_needs_approval_false_with_local_runs_without_token_in_confirm_mode(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx, replace(req(), local=True, needs_approval=False))
    assert outcome.status == "done"


async def test_needs_approval_false_without_local_is_refused_before_anything_runs(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    with pytest.raises(SafetyProblem) as problem:
        await run(ctx, replace(req(), needs_approval=False))
    assert problem.value.key == "write.approval_exempt_not_local"
    assert ctx.executed == [] and ctx.readers == [] and events(ctx) == []
    with pytest.raises(SafetyProblem):
        await run(ctx, replace(req(), needs_approval=False), dry_run=True)


def test_exempt_key_is_in_both_languages() -> None:
    entry = MESSAGES["write.approval_exempt_not_local"]
    assert entry["en"] and entry["pt-BR"]  # type: ignore[index]


# AST rules: who may say "scheduled" and who may skip approval

SCHEDULED_ALLOWED = {"src/feedhelm_mcp/scheduling/guard_port.py"}
AUTOREPLY_ALLOWED = {"src/feedhelm_mcp/autoreply/guard_port.py"}
AUTOREPLY_AI_ALLOWED = {"src/feedhelm_mcp/autoreply/ai/guard_port.py"}
# cancel_scheduled only reduces posting; mark_comment_handled only suppresses automatic replies. Both are
# local bookkeeping writes. No other file may skip approval.
EXEMPT_ALLOWED = {
    "src/feedhelm_mcp/tools/schedule_manage.py",
    "src/feedhelm_mcp/tools/comment_inbox.py",
}


def offenders(source: str, keyword: str, value: object) -> bool:
    return any(
        isinstance(node, ast.keyword)
        and node.arg == keyword
        and isinstance(node.value, ast.Constant)
        and node.value.value == value
        for node in ast.walk(ast.parse(source))
    )


def files_using(keyword: str, value: object) -> set[str]:
    return {
        p.relative_to(ROOT).as_posix()
        for p in PKG.rglob("*.py")
        if offenders(p.read_text(encoding="utf-8"), keyword, value)
    }


def test_only_the_scheduled_guard_port_may_claim_origin_scheduled() -> None:
    assert files_using("origin", "scheduled") <= SCHEDULED_ALLOWED


def test_only_the_autoreply_guard_port_may_claim_origin_autoreply() -> None:
    assert files_using("origin", "autoreply") <= AUTOREPLY_ALLOWED
    assert files_using("origin", "autoreply") == AUTOREPLY_ALLOWED


def test_only_the_ai_guard_port_may_claim_origin_autoreply_ai() -> None:
    assert files_using("origin", "autoreply_ai") <= AUTOREPLY_AI_ALLOWED
    assert files_using("origin", "autoreply_ai") == AUTOREPLY_AI_ALLOWED


def test_the_ai_send_flag_is_only_ever_set_by_the_ai_guard_port() -> None:
    users = {
        p.relative_to(ROOT).as_posix()
        for p in PKG.rglob("*.py")
        if "ai_send_mode" in p.read_text(encoding="utf-8")
    }
    allowed = AUTOREPLY_AI_ALLOWED | {
        "src/feedhelm_mcp/safety/guard.py",
        "src/feedhelm_mcp/safety/models.py",
    }
    assert users <= allowed


def test_only_cancel_may_skip_approval() -> None:
    assert files_using("needs_approval", False) <= EXEMPT_ALLOWED


def test_exactly_the_two_reasoned_files_skip_approval() -> None:
    assert files_using("needs_approval", False) == EXEMPT_ALLOWED


def _exempt_requests(source: str) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and any(
            kw.arg == "needs_approval" and isinstance(kw.value, ast.Constant) and kw.value.value is False
            for kw in node.keywords
        )
    ]


def test_the_inbox_exemption_is_local_and_only_for_mark_comment_handled() -> None:
    source = (ROOT / "src" / "feedhelm_mcp" / "tools" / "comment_inbox.py").read_text(encoding="utf-8")
    calls = _exempt_requests(source)
    assert len(calls) == 1
    keywords = {kw.arg: kw.value for kw in calls[0].keywords}
    assert isinstance(keywords["tool"], ast.Constant) and keywords["tool"].value == "mark_comment_handled"
    assert isinstance(keywords["local"], ast.Constant) and keywords["local"].value is True


def test_a_third_file_skipping_approval_is_caught() -> None:
    planted = "WriteRequest(tool='delete_comment', capability='comments', args={}, needs_approval=False)"
    assert offenders(planted, "needs_approval", False)
    assert "src/feedhelm_mcp/tools/comment_writes.py" not in EXEMPT_ALLOWED
    assert len(_exempt_requests(planted)) == 1


def test_the_ast_rules_catch_a_planted_offender() -> None:
    assert offenders("x = WriteRequest(tool='t', origin='scheduled')", "origin", "scheduled")
    assert offenders('replace(r, origin="scheduled")', "origin", "scheduled")
    assert offenders("replace(r, origin='autoreply')", "origin", "autoreply")
    assert offenders("replace(r, origin='autoreply_ai')", "origin", "autoreply_ai")
    assert not offenders("replace(r, origin='autoreply_ai')", "origin", "autoreply")
    assert offenders("f(needs_approval=False)", "needs_approval", False)
    assert not offenders("f(origin='interactive')", "origin", "scheduled")
    assert not offenders("f(needs_approval=True)", "needs_approval", False)


async def test_autoreply_origin_runs_in_confirm_mode_without_a_token(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx, replace(req(), origin="autoreply"))
    assert outcome.status == "done" and ctx.executed == [1]
    assert {e.origin for e in events(ctx)} == {"autoreply"}
    assert ctx.pending.list_open() == []


async def test_autoreply_origin_still_needs_the_capability(tmp_path: Path) -> None:
    ctx = make(tmp_path, capabilities=())
    with pytest.raises(SafetyProblem) as problem:
        await run(ctx, replace(req(), origin="autoreply"))
    assert problem.value.key == "write.not_enabled" and ctx.executed == []


async def test_autoreply_origin_still_respects_caps(tmp_path: Path) -> None:
    ctx = make(tmp_path, limits={"write_burst_max": 5})
    with pytest.raises(SafetyProblem) as problem:
        for i in range(6):
            await run(ctx, replace(req(args={**ARGS, "n": i}), origin="autoreply"))
    assert problem.value.key == "write.cap_reached"


async def test_autoreply_ai_origin_is_not_given_the_approval_skip(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx, replace(req(), origin="autoreply_ai"))
    assert outcome.status == "approval_required" and ctx.executed == []


async def test_ai_origin_needs_approval_in_confirm_mode_unless_the_send_flag_is_set(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    draft_like = await run(ctx, replace(req(), origin="autoreply_ai"))
    assert draft_like.status == "approval_required" and ctx.executed == []
    sending = await run(ctx, replace(req(), origin="autoreply_ai", ai_send_mode=True))
    assert sending.status == "done" and ctx.executed == [1]
    assert {e.origin for e in events(ctx) if e.event in ("started", "done")} == {"autoreply_ai"}


async def test_the_send_flag_does_not_help_any_other_origin(tmp_path: Path) -> None:
    ctx = make(tmp_path, mode="confirm")
    outcome = await run(ctx, replace(req(), ai_send_mode=True))  # an interactive request
    assert outcome.status == "approval_required" and ctx.executed == []


async def test_ai_origin_still_needs_the_capability_and_respects_the_caps(tmp_path: Path) -> None:
    ctx = make(tmp_path, capabilities=())
    with pytest.raises(SafetyProblem):
        await run(ctx, replace(req(), origin="autoreply_ai", ai_send_mode=True))
    ctx2 = make(tmp_path / "two", limits={"write_burst_max": 5})
    with pytest.raises(SafetyProblem) as problem:
        for i in range(6):
            await run(ctx2, replace(req(args={**ARGS, "n": i}), origin="autoreply_ai", ai_send_mode=True))
    assert problem.value.key == "write.cap_reached"

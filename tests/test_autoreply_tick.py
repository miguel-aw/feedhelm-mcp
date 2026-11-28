"""One autoreply pass inside the runner tick: gates, order, catch-up, spacing (AUTO-04/05/06/07)."""

import itertools
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
import respx

from feedhelm_mcp.autoreply.gate import GateReason, autoreply_gate
from feedhelm_mcp.autoreply.killswitch import KEY_PAUSED
from feedhelm_mcp.autoreply.model import InboxState
from feedhelm_mcp.autoreply.paths import pass_lock_path
from feedhelm_mcp.autoreply.send import SendOutcome
from feedhelm_mcp.autoreply.tick import PassReport, run_autoreply_pass
from feedhelm_mcp.runner import blocks
from feedhelm_mcp.runner.autoreply_hook import run_autoreply_after_tick
from feedhelm_mcp.safety.audit import AuditEntry
from feedhelm_mcp.safety.process_lock import try_lock
from tests.fakes.autoreply_rig import OWN, AutoreplyRig, autoreply_rig
from tests.fakes.engage_graph import comment_payload, comments_list
from tests.fakes.graph_fixtures import media_item_payload
from tests.fakes.publish_graph import IG, VERSION, recent_media_route

MEDIA = "17920000001"


def account(router: respx.MockRouter) -> respx.Route:
    return router.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": OWN, "media_count": 3})


def feed(rig: AutoreplyRig, comments: list[tuple[str, str, str]]) -> respx.Route:
    """One post whose newest-first comments are (id, text, username); each has a reply thread."""
    stamp = rig.wall_now().strftime("%Y-%m-%dT%H:%M:%S+0000")
    listing = recent_media_route(
        rig.router, [media_item_payload(id=MEDIA, comments_count=len(comments), timestamp=stamp)]
    )
    items = [
        comment_payload(cid, text=text, username=user, at=rig.wall_now()) for cid, text, user in comments
    ]
    comments_list(rig.router, MEDIA, items)
    for cid, _text, _user in comments:
        rig.thread(cid)
    return listing


async def pass_(rig: AutoreplyRig) -> PassReport:
    return await run_autoreply_pass(rig.deps)


def gate_lines(rig: AutoreplyRig) -> list[str]:
    return [ln["payload"]["reason"] for ln in rig.audit_lines() if ln["tool"] == "autoreply.gate"]


async def test_the_full_pass_polls_triages_and_sends_one_reply(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        feed(rig, [("18000000301", "thanks so much!", "fan_one"), ("18000000302", "thank you", "fan_two")])
        report = await pass_(rig)
        assert report.polled and report.ingested == 2 and report.matched == 2
        assert report.send is SendOutcome.REPLIED
        posts = [c for c in fake_graph.calls if c.request.method == "POST"]
        assert len(posts) == 1
        states = {r.comment_id: r.state for r in rig.store.rows_in_states(list(InboxState))}
        assert sorted(s.value for s in states.values()) == ["matched", "replied"]
        origins = {ln["origin"] for ln in rig.audit_lines()}
        assert origins == {"autoreply"}


async def test_a_second_pass_inside_the_interval_sends_nothing_and_a_later_one_sends_the_next(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        feed(rig, [("18000000301", "thanks so much!", "fan_one"), ("18000000302", "thank you", "fan_two")])
        await pass_(rig)
        rig.advance(60)
        second = await pass_(rig)
        assert second.send is None and second.wait == "interval"
        rig.advance(16 * 60)
        third = await pass_(rig)
        assert third.send is SendOutcome.REPLIED
        assert sum(1 for c in fake_graph.calls if c.request.method == "POST") == 2


async def test_with_nothing_to_do_a_pass_makes_no_graph_call(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        recent_media_route(fake_graph, [])
        await pass_(rig)
        before = len(fake_graph.calls)
        rig.advance(60)
        again = await pass_(rig)
        assert len(fake_graph.calls) == before and not again.polled


@pytest.mark.parametrize(
    "reason",
    [
        GateReason.PAUSED,
        GateReason.HALTED,
        GateReason.BLOCKED,
        GateReason.NO_CAPABILITY,
        GateReason.NO_TOKEN,
        GateReason.OFF,
    ],
)
async def test_each_gate_stops_the_pass_before_any_graph_call_and_is_noted_once(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, reason: GateReason
) -> None:
    capability = [] if reason is GateReason.NO_CAPABILITY else ["comments"]
    async with autoreply_rig(tmp_path, canary, fake_graph, write_capabilities=capability) as rig:
        rig.matched()
        deps = rig.deps
        if reason is GateReason.PAUSED:
            rig.pause_flag().touch()
        elif reason is GateReason.HALTED:
            blocks.halt(rig.base.store)
        elif reason is GateReason.BLOCKED:
            blocks.set_block(rig.base.store, blocks.BLOCK_RATE_LIMIT, rig.now, 3600)
        elif reason is GateReason.NO_TOKEN:
            deps = replace(deps, token_source=None)
        elif reason is GateReason.OFF:
            rig.store._db.execute("DELETE FROM autoreply_state WHERE key = 'enabled_at'")
        first = await run_autoreply_pass(deps)
        await run_autoreply_pass(deps)
        assert first.gate is reason
        assert len(fake_graph.calls) == 0
        assert gate_lines(rig) == [reason.value]  # noted once, not once per tick


async def test_a_db_pause_flag_alone_also_stops_the_pass(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        rig.store.kv_set(KEY_PAUSED, "1")
        assert (await pass_(rig)).gate is GateReason.PAUSED and len(fake_graph.calls) == 0


async def test_a_changed_gate_reason_is_noted_again(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        rig.pause_flag().touch()
        await pass_(rig)
        rig.pause_flag().unlink()
        blocks.halt(rig.base.store)
        await pass_(rig)
        assert gate_lines(rig) == ["paused", "halted"]


def test_the_gate_function_orders_its_checks(tmp_path: Path) -> None:
    # no store at all is the off state, whatever else is true
    assert (
        autoreply_gate(
            capabilities=["comments"],
            token_source="env",
            ig_user_id=IG,
            store=None,
            state_dir=tmp_path,
            halted=True,
            blocked=True,
        )
        is GateReason.OFF
    )


async def test_an_invalid_rules_file_keeps_rows_waiting_and_sends_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        rig.write_rules("version = 3\n")
        account(fake_graph)
        feed(rig, [("18000000301", "thanks so much!", "fan_one")])
        report = await pass_(rig)
        assert report.polled and report.rules_invalid and report.matched == 0
        assert not [c for c in fake_graph.calls if c.request.method == "POST"]
        assert rig.state_of("18000000301") is InboxState.WAITING


async def test_a_pause_that_appears_after_the_poll_skips_the_send(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        listing = feed(rig, [("18000000301", "thanks so much!", "fan_one")])

        def pause_then_answer(request: httpx.Request) -> httpx.Response:
            rig.pause_flag().touch()  # the person pauses while the poll is running
            return httpx.Response(200, json={"data": [media_item_payload(id=MEDIA, comments_count=1)]})

        listing.mock(side_effect=pause_then_answer)
        report = await pass_(rig)
        assert report.send is None
        assert not [c for c in fake_graph.calls if c.request.method == "POST"]


async def test_catch_up_after_a_nine_hour_sleep_polls_once_and_drains_within_the_caps(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        account(fake_graph)
        listing = recent_media_route(fake_graph, [])
        ids = [f"1800000{i:04d}" for i in range(40)]
        for n, cid in enumerate(ids):
            age = 20 * 3600 + n * 600 if n < 20 else 600 + n * 60  # 20 will be older than a day, 20 fresh
            rig.matched(cid, age_seconds=age, username_key=f"user_{n}")
            rig.thread(cid)
        rig.advance(9 * 3600)  # the Mac slept
        first = await pass_(rig)
        assert first.polled and listing.call_count == 1
        replied = [i for i in ids if rig.state_of(i) is InboxState.REPLIED]
        too_old = [r for r in rig.store.rows_in_states([InboxState.SKIPPED]) if r.reason == "too_old"]
        assert len(replied) == 1 and len(too_old) == 20
        for _ in range(24 * 6):  # twenty-four simulated hours in ten-minute steps
            rig.advance(10 * 60)
            await pass_(rig)
        times = sorted(i.at for i in rig.store.intents(0))
        assert 2 <= len(times) <= 15
        assert all(b - a >= 10 * 60 for a, b in itertools.pairwise(times))
        for start in times:
            assert sum(1 for t in times if start <= t < start + 3600) <= 3
            assert sum(1 for t in times if start <= t < start + 86400) <= 15


async def test_a_scheduled_write_that_just_started_delays_the_send(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, write_min_interval_seconds=300) as rig:
        account(fake_graph)
        recent_media_route(fake_graph, [])
        thread = rig.thread()
        rig.matched()
        rig.deps.audit.append(
            AuditEntry(
                tool="publish_image",
                capability="publish",
                event="started",
                mode="auto",
                payload_hash="h" * 64,
                origin="scheduled",
            )
        )
        first = await pass_(rig)
        assert first.send is None and first.wait == "spacing" and thread.posts == 0
        rig.advance(301)
        second = await pass_(rig)
        assert second.send is SendOutcome.REPLIED and thread.posts == 1


async def test_an_exhausted_global_write_cap_blocks_the_send(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph, write_cap_per_hour=1) as rig:
        account(fake_graph)
        recent_media_route(fake_graph, [])
        thread = rig.thread()
        rig.matched()
        rig.deps.audit.append(
            AuditEntry(
                tool="publish_image",
                capability="publish",
                event="started",
                mode="auto",
                payload_hash="h" * 64,
                origin="scheduled",
            )
        )
        report = await pass_(rig)
        assert report.send is SendOutcome.REFUNDED and thread.posts == 0
        assert rig.state_of() is InboxState.MATCHED


async def test_a_busy_pass_lock_skips_without_error(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        lock = try_lock(pass_lock_path(rig.state_dir))
        assert lock is not None
        try:
            report = await pass_(rig)
        finally:
            lock.release()
        assert report.busy and len(fake_graph.calls) == 0


async def test_an_exception_inside_the_pass_is_contained(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:

        def broken() -> object:
            raise RuntimeError("boom with CANARY text")

        report = await run_autoreply_pass(replace(rig.deps, rules_loader=broken))  # type: ignore[arg-type]
        assert report.error and "CANARY" not in repr(report)


async def test_the_shell_hook_does_nothing_and_creates_nothing_when_the_feature_is_off(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from tests.fakes.schedule_rig import schedule_rig

    async with schedule_rig(tmp_path, canary, write_capabilities=["comments"]) as base:
        before = sorted(p.name for p in base.state_dir.rglob("*"))
        report = await run_autoreply_after_tick(base.deps, tmp_path)
        assert report is None
        assert sorted(p.name for p in base.state_dir.rglob("*")) == before
        assert len(fake_graph.calls) == 0
        assert not (base.state_dir / "autoreply").exists()


async def test_the_shell_hook_never_raises_into_the_tick(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        report = await run_autoreply_after_tick(rig.base.deps, tmp_path)  # no routes mocked: reads fail
        assert report is not None


@pytest.mark.parametrize("hook_raises", [False, True])
async def test_the_runner_tick_command_runs_the_pass_after_the_tick_and_always_exits_zero(
    monkeypatch: pytest.MonkeyPatch, hook_raises: bool
) -> None:
    import argparse

    from feedhelm_mcp.cli import runner as cli_runner
    from feedhelm_mcp.redact.redactor import Redactor
    from feedhelm_mcp.runner.tick import TickReport

    calls: list[str] = []

    async def fake_tick(deps: object) -> TickReport:
        calls.append("tick")
        return TickReport()

    async def fake_after(deps: object, config_dir: Path) -> None:
        calls.append("autoreply")
        if hook_raises:
            raise RuntimeError("boom")

    monkeypatch.setattr(cli_runner, "run_tick", fake_tick)
    monkeypatch.setattr(cli_runner, "run_autoreply_after_tick", fake_after)
    args = argparse.Namespace(config=None, env_file=None, lang="en")
    assert await cli_runner.cmd_runner_tick(args, Redactor()) == 0
    assert calls == ["tick", "autoreply"]

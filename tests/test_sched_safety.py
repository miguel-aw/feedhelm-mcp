"""The runner applies every interactive safety rule: gate, account, lock stop, rate limit, spacing, caps."""

from pathlib import Path

import respx

from feedhelm_mcp.runner.tick import run_tick
from feedhelm_mcp.safety.process_lock import try_lock
from feedhelm_mcp.safety.wiring import WRITE_LOCK_NAME
from feedhelm_mcp.scheduling.model import RunnerKey, ScheduleState
from tests.fakes.graph_fixtures import error_body
from tests.fakes.publish_graph import (
    IG,
    account_route,
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.schedule_rig import IMAGE_ARGS, ScheduleRig, schedule_rig

CID = "17910000001"
MID = "17920000001"
OTHER = "999000111"


def _happy(router: respx.MockRouter) -> respx.Route:
    account_route(router)
    quota_route(router)
    create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    readback_route(router, MID, caption=IMAGE_ARGS["caption"])
    return publish_route(router, MID)


def _gets_of_account(router: respx.MockRouter) -> int:
    return sum(1 for c in router.calls if c.request.method == "GET" and c.request.url.path.endswith(f"/{IG}"))


def _state(rig: ScheduleRig, schedule_id: str) -> ScheduleState:
    row = rig.store.get(schedule_id)
    assert row is not None
    return row.state


async def test_publishing_turned_off_means_zero_requests_then_missed_with_the_reason(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary, write_capabilities=[]) as rig:
        item = rig.add(due_in=-30)
        await run_tick(rig.deps)
        assert not fake_graph.calls and _state(rig, item.schedule_id) is ScheduleState.QUEUED
        rig.wall.advance(3 * 3600)
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.MISSED
        assert row.error_key == "sched.missed_publish_off" and not fake_graph.calls


async def test_no_token_or_no_account_means_zero_requests_then_missed_with_the_reason(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    for overrides, token in (({}, False), ({"ig_user_id": None}, True)):
        async with schedule_rig(tmp_path / str(token), canary, token=token, **overrides) as rig:
            item = rig.add(due_in=-30)
            await run_tick(rig.deps)
            rig.wall.advance(3 * 3600)
            await run_tick(rig.deps)
            row = rig.store.get(item.schedule_id)
            assert row is not None and row.state is ScheduleState.MISSED
            assert row.error_key == "sched.missed_no_token"
    assert not fake_graph.calls


async def test_the_account_is_read_once_per_tick_and_only_when_there_is_work(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        await run_tick(rig.deps)
        assert not fake_graph.calls
        rig.add(due_in=-30)
        await run_tick(rig.deps)
        assert _gets_of_account(fake_graph) == 1


async def test_a_different_configured_account_fails_the_row_with_nothing_sent(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _happy(fake_graph)
    async with schedule_rig(tmp_path, canary, ig_user_id=OTHER) as rig:
        item = rig.add(due_in=-30)
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.FAILED
        assert row.error_key == "sched.account_changed" and publish.call_count == 0


async def test_an_account_read_that_answers_another_id_fails_the_row(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _happy(fake_graph)
    fake_graph.get(f"/v27.0/{IG}").respond(200, json={"id": OTHER, "username": "someone_else"})
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add(due_in=-30)
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.FAILED
        assert row.error_key == "sched.account_changed" and publish.call_count == 0


async def test_an_account_lock_halts_the_runner_for_every_later_tick(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    create = create_route(fake_graph, [CID])
    create.mock(side_effect=None)
    create.respond(400, json=error_body(200, 5258005))
    async with schedule_rig(tmp_path, canary) as rig:
        first = rig.add(due_in=-30)
        second = rig.add(due_in=-20)
        await run_tick(rig.deps)
        row = rig.store.get(first.schedule_id)
        assert row is not None and row.state is ScheduleState.FAILED and row.error_key == "fix.account_locked"
        assert rig.store.runner_get(RunnerKey.HALTED_REASON) == "account_locked"
        seen = len(fake_graph.calls)
        for _ in range(3):
            rig.wall.advance(60)
            report = await run_tick(rig.deps)
            assert report.skipped == "halted"
        assert len(fake_graph.calls) == seen
        assert _state(rig, second.schedule_id) is ScheduleState.QUEUED


async def test_a_rate_limit_requeues_and_blocks_until_it_passes(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    create = create_route(fake_graph, [CID])
    create.mock(side_effect=None)
    create.respond(400, json=error_body(613))
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add(due_in=-30)
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.QUEUED
        blocked = float(rig.store.runner_get(RunnerKey.BLOCKED_UNTIL) or 0)
        assert blocked > rig.now
        seen = len(fake_graph.calls)
        rig.wall.advance(10)
        report = await run_tick(rig.deps)
        assert report.skipped == "blocked" and len(fake_graph.calls) == seen
        rig.wall.advance(blocked - rig.now + 1)
        rig.new_process()
        create.mock(side_effect=None)
        create.respond(200, json={"id": CID})
        await run_tick(rig.deps)
        assert _state(rig, item.schedule_id) is ScheduleState.PUBLISHED
        assert rig.store.runner_get(RunnerKey.BLOCKED_UNTIL) is None


async def test_an_invalid_token_blocks_claims_and_the_item_is_missed_with_that_reason(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _happy(fake_graph)
    fake_graph.get(f"/v27.0/{IG}").respond(400, json=error_body(190))
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add(due_in=-30)
        await run_tick(rig.deps)
        assert _state(rig, item.schedule_id) is ScheduleState.QUEUED
        assert rig.store.runner_get(RunnerKey.BLOCKED_REASON) == "token"
        rig.wall.advance(3 * 3600)
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.MISSED
        assert row.error_key == "sched.missed_no_token" and publish.call_count == 0


async def test_a_reached_cap_requeues_without_using_an_attempt_and_stops(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary, write_cap_per_hour=1) as rig:
        first = rig.add(due_in=-30)
        second = rig.add(due_in=-20)
        await run_tick(rig.deps)
        assert _state(rig, first.schedule_id) is ScheduleState.PUBLISHED
        rig.wall.advance(60)
        await run_tick(rig.deps)
        row = rig.store.get(second.schedule_id)
        assert row is not None and row.state is ScheduleState.QUEUED and row.attempts == 0
        assert float(rig.store.runner_get(RunnerKey.BLOCKED_UNTIL) or 0) > rig.now


async def test_a_recent_meta_write_makes_the_tick_skip_its_claims(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary, write_min_interval_seconds=30) as rig:
        first = rig.add(due_in=-30)
        second = rig.add(due_in=-20)
        await run_tick(rig.deps)
        assert _state(rig, first.schedule_id) is ScheduleState.PUBLISHED
        rig.wall.advance(10)
        await run_tick(rig.deps)
        assert _state(rig, second.schedule_id) is ScheduleState.QUEUED
        rig.wall.advance(60)
        await run_tick(rig.deps)
        assert _state(rig, second.schedule_id) is ScheduleState.PUBLISHED


async def test_a_held_write_lock_makes_the_runner_wait_for_the_next_tick(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add(due_in=-30)
        held = try_lock(rig.state_dir / WRITE_LOCK_NAME)
        assert held is not None
        await run_tick(rig.deps)
        held.release()
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.QUEUED and row.attempts == 0
        assert not any(c.request.method == "POST" for c in fake_graph.calls)
        rig.wall.advance(60)
        await run_tick(rig.deps)
        assert _state(rig, item.schedule_id) is ScheduleState.PUBLISHED


async def test_five_overdue_items_go_out_one_per_tick(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        ids = [rig.add(due_in=-100 + n).schedule_id for n in range(5)]
        for expected in range(1, 6):
            await run_tick(rig.deps)
            rig.wall.advance(60)
            assert sum(_state(rig, i) is ScheduleState.PUBLISHED for i in ids) == expected
        assert publish.call_count == 5

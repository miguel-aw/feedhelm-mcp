"""One runner tick: on-time publish through the normal publish path, miss, catch-up, lock, notices."""

from pathlib import Path

import httpx
import respx

from feedhelm_mcp.runner.tick import run_tick
from feedhelm_mcp.safety.process_lock import try_lock
from feedhelm_mcp.scheduling.model import RunnerKey, ScheduleState
from feedhelm_mcp.scheduling.spool import spool_dir
from tests.fakes.publish_graph import (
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


def _happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    account_route(router)
    quota_route(router)
    create = create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption=IMAGE_ARGS["caption"])
    return create, publish


def _writes(router: respx.MockRouter) -> int:
    return sum(1 for call in router.calls if call.request.method == "POST")


async def test_a_due_item_is_published_once_through_the_guard(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add(due_in=-30)
        report = await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None
        assert row.state is ScheduleState.PUBLISHED and row.media_id == MID
        assert row.late_seconds is None and row.reported_at is None
        assert create.call_count == 1 and publish.call_count == 1
        assert report.published == 1 and report.skipped is None
        job = rig.jobs.get(row.job_id or "")
        assert job is not None and job.state in ("verified", "done")
        events = [(line["event"], line["origin"]) for line in rig.audit_lines()]
        assert ("started", "scheduled") in events and ("done", "scheduled") in events
        assert row.attempts == 1


async def test_the_job_id_is_on_the_row_before_the_first_graph_request(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    create, _ = _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add()
        seen: list[str | None] = []

        def spy(request: httpx.Request) -> httpx.Response:
            row = rig.store.get(item.schedule_id)
            seen.append(None if row is None else row.job_id)
            return httpx.Response(200, json={"id": CID})

        create.mock(side_effect=spy)  # the container create is the first write of the attempt
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and seen == [row.job_id] and row.job_id is not None


async def test_an_item_past_grace_is_missed_with_no_graph_call(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with schedule_rig(tmp_path, canary, schedule_grace_minutes=120) as rig:
        item = rig.add(due_in=-3 * 3600)
        report = await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.MISSED
        assert row.error_key == "sched.missed" and report.missed == 1
        assert not fake_graph.calls


async def test_an_item_inside_grace_publishes_late_and_remembers_it(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add(due_in=-1800)
        await run_tick(rig.deps)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.PUBLISHED
        assert row.late_seconds is not None and 1790 <= row.late_seconds <= 1900
        assert row.reported_at is None


async def test_a_gap_between_ticks_is_recorded_and_every_tick_beats(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with schedule_rig(tmp_path, canary) as rig:
        await run_tick(rig.deps)
        first = float(rig.store.runner_get(RunnerKey.LAST_TICK_AT) or 0)
        assert rig.store.runner_get(RunnerKey.OFFLINE_GAP_FROM) is None
        rig.wall.advance(20 * 60)
        await run_tick(rig.deps)
        assert float(rig.store.runner_get(RunnerKey.LAST_TICK_AT) or 0) == first + 20 * 60
        assert float(rig.store.runner_get(RunnerKey.OFFLINE_GAP_FROM) or 0) == first
        assert float(rig.store.runner_get(RunnerKey.OFFLINE_GAP_TO) or 0) == first + 20 * 60


async def test_a_tick_while_the_lock_is_held_does_nothing(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add()
        held = try_lock(rig.state_dir / "runner" / "tick.lock")
        assert held is not None
        report = await run_tick(rig.deps)
        held.release()
        assert report.skipped == "busy"
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.QUEUED
        assert rig.store.runner_get(RunnerKey.LAST_TICK_AT) is None
        assert not fake_graph.calls


async def test_a_halted_runner_does_not_touch_meta(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    async with schedule_rig(tmp_path, canary) as rig:
        item = rig.add()
        rig.store.runner_set(RunnerKey.HALTED_REASON, "account_locked")
        report = await run_tick(rig.deps)
        assert report.skipped == "halted" and not fake_graph.calls
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.QUEUED


def _spool_item(rig: ScheduleRig, due_in: float, marker: str) -> tuple[str, Path]:
    name = f"{marker * 32}.mp4"
    path = spool_dir(rig.state_dir) / name
    path.write_bytes(b"clip")
    return rig.add(due_in=due_in, spool_name=name).schedule_id, path


async def test_the_spool_is_deleted_after_a_publish_and_kept_for_a_missed_item(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary, schedule_missed_keep_days=7) as rig:
        _, done_path = _spool_item(rig, -30, "1")
        _, late_path = _spool_item(rig, -5 * 3600, "2")
        await run_tick(rig.deps)
        assert not done_path.exists()
        assert late_path.exists()
        rig.wall.advance(8 * 86400)
        await run_tick(rig.deps)
        assert not late_path.exists()


async def test_the_report_has_counts_and_no_caption_text(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        rig.add()
        report = await run_tick(rig.deps)
        assert IMAGE_ARGS["caption"] not in repr(report)
        assert (report.published, report.missed, report.failed, report.resumed) == (1, 0, 0, 0)

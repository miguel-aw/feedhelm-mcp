"""Crash matrix: a `running` row is only resumed, and media_publish leaves at most once, over any ticks."""

from collections.abc import Callable
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.publish.jobs import PublishJobs, new_job_id
from feedhelm_mcp.runner.tick import run_tick
from feedhelm_mcp.scheduling.model import ScheduledItem, ScheduleState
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
HASH = "f" * 64
NOT_RESUMABLE = "publish.job_not_resumable"

type Seed = Callable[[PublishJobs, str], None]


def _routes(router: respx.MockRouter, status: str = "FINISHED") -> respx.Route:
    account_route(router)
    quota_route(router)
    create_route(router, [CID])
    status_route(router, CID, [(status, None)])
    readback_route(router, MID, caption=IMAGE_ARGS["caption"])
    return publish_route(router, MID)


def _job(jobs: PublishJobs, job_id: str) -> None:
    jobs.create(job_id, "publish_image", "image", HASH, 0)


def _container(jobs: PublishJobs, job_id: str) -> None:
    _job(jobs, job_id)
    jobs.set_container(job_id, CID)


def _processing(jobs: PublishJobs, job_id: str) -> None:
    _container(jobs, job_id)
    jobs.mark_processing(job_id)


def _sent(jobs: PublishJobs, job_id: str) -> None:
    _container(jobs, job_id)
    jobs.mark_publish_sent(job_id)


def _unknown(jobs: PublishJobs, job_id: str) -> None:
    _sent(jobs, job_id)
    jobs.mark_unknown(job_id, "publish.ambiguous")


def _published(jobs: PublishJobs, job_id: str) -> None:
    _sent(jobs, job_id)
    jobs.mark_published(job_id, MID, None)


def _verified(jobs: PublishJobs, job_id: str) -> None:
    _published(jobs, job_id)
    jobs.mark_verified(job_id, True, True)


def _done(jobs: PublishJobs, job_id: str) -> None:
    _verified(jobs, job_id)
    jobs.mark_done(job_id)


def _failed(jobs: PublishJobs, job_id: str) -> None:
    _container(jobs, job_id)
    jobs.mark_failed(job_id, "fix.publish_container_expired")


def _uploaded(jobs: PublishJobs, job_id: str) -> None:
    _job(jobs, job_id)
    jobs.mark_uploaded(job_id, "obj-key", "masked")


def _running(rig: ScheduleRig, seed: Seed | None, due_in: float = -60.0) -> ScheduledItem:
    item = rig.add(due_in=due_in)
    job_id = new_job_id()
    assert rig.store.claim(item.schedule_id, job_id)
    if seed is not None:
        seed(rig.jobs, job_id)
    row = rig.store.get(item.schedule_id)
    assert row is not None
    return row


async def _three_ticks(rig: ScheduleRig) -> None:
    for _ in range(3):
        await run_tick(rig.deps)
        rig.wall.advance(60)


def _state(rig: ScheduleRig, item: ScheduledItem) -> ScheduleState:
    row = rig.store.get(item.schedule_id)
    assert row is not None
    return row.state


async def test_no_job_row_means_nothing_was_sent_so_it_publishes_once(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, None)
        await _three_ticks(rig)
        assert _state(rig, item) is ScheduleState.PUBLISHED
        assert publish.call_count == 1


@pytest.mark.parametrize("seed", [_job, _uploaded])
async def test_a_job_without_a_container_is_requeued_and_a_new_container_publishes_once(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, seed: Seed
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, seed)
        await run_tick(rig.deps)
        assert _state(rig, item) is ScheduleState.QUEUED
        await _three_ticks(rig)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.PUBLISHED and row.attempts == 2
        assert publish.call_count == 1


async def test_a_job_without_a_container_that_keeps_failing_ends_failed(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, _job)
        assert rig.store.requeue(item.schedule_id) and rig.store.claim(item.schedule_id, new_job_id())
        assert rig.store.requeue(item.schedule_id) and rig.store.claim(item.schedule_id, new_job_id())
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.attempts == 3 and row.job_id is not None
        _job(rig.jobs, row.job_id)
        await run_tick(rig.deps)
        final = rig.store.get(item.schedule_id)
        assert final is not None and final.state is ScheduleState.FAILED
        assert publish.call_count == 0


@pytest.mark.parametrize("seed", [_container, _processing])
async def test_a_finished_container_is_published_once_by_the_resume(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, seed: Seed
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, seed)
        await _three_ticks(rig)
        assert _state(rig, item) is ScheduleState.PUBLISHED
        assert publish.call_count == 1
        tools = [(line["tool"], line["origin"]) for line in rig.audit_lines() if line["event"] == "started"]
        assert tools == [("continue_publish", "scheduled")]


@pytest.mark.parametrize("seed", [_sent, _unknown])
async def test_a_publish_in_doubt_is_never_sent_again(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, seed: Seed
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, seed)
        await _three_ticks(rig)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.UNKNOWN
        assert row.error_key == "sched.check_instagram"
        assert publish.call_count == 0


@pytest.mark.parametrize("seed", [_verified, _done])
async def test_a_finished_job_marks_the_row_published_without_any_graph_call(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter, seed: Seed
) -> None:
    _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, seed)
        await _three_ticks(rig)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.PUBLISHED and row.media_id == MID
        assert not fake_graph.calls


async def test_a_published_job_finishes_its_read_back_by_reading_only(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, _published)
        await _three_ticks(rig)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.PUBLISHED and row.media_id == MID
        assert publish.call_count == 0
        assert all(call.request.method == "GET" for call in fake_graph.calls)


async def test_a_definitively_failed_job_fails_the_row_with_its_key(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph)
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, _failed)
        await _three_ticks(rig)
        row = rig.store.get(item.schedule_id)
        assert row is not None and row.state is ScheduleState.FAILED
        assert row.error_key == "fix.publish_container_expired"
        assert publish.call_count == 0


async def test_a_running_row_is_never_marked_missed_even_two_days_late(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    publish = _routes(fake_graph, status="IN_PROGRESS")
    async with schedule_rig(tmp_path, canary) as rig:
        item = _running(rig, _processing, due_in=-2 * 86400)
        await _three_ticks(rig)
        assert _state(rig, item) is ScheduleState.RUNNING
        assert publish.call_count == 0

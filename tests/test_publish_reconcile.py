"""Reconcile an unknown publish from Meta's own state: container status, then recent media. Reads only."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.publish.builder import image_params
from feedhelm_mcp.publish.executor import ContainerPlan
from feedhelm_mcp.publish.jobs import JobRecord, new_job_id
from feedhelm_mcp.publish.reconcile import pick_candidate, reconcile
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from tests.fakes.publish_graph import (
    IG,
    create_route,
    publish_fails,
    publish_times_out,
    readback_route,
    recent_media_route,
    status_route,
)
from tests.fakes.publish_rig import PublishRig, publish_rig

CID = "17910000001"
MID = "17920000001"
URL = "https://media.example.test/a.jpg"
IMAGE = ContainerPlan(kind="image", params=image_params(URL, "hello", ai=True), caption="hello", ai=True)
SENT = datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC).timestamp()


def _job(rig: PublishRig) -> JobRecord:
    job_id = new_job_id()
    rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
    rig.jobs.set_container(job_id, CID)
    rig.jobs.mark_publish_sent(job_id)
    job = rig.jobs.get(job_id)
    assert job is not None
    return job


def test_pick_candidate_selects_exactly_one_recent_row() -> None:
    rows: list[object] = [{"id": "1", "timestamp": "2026-11-20T12:00:20+0000"}]
    assert pick_candidate(rows, SENT, 120) == "1"
    assert pick_candidate([], SENT, 120) is None
    two = [*rows, {"id": "2", "timestamp": "2026-11-20T12:01:00+0000"}]
    assert pick_candidate(two, SENT, 120) is None  # never guesses
    old: list[object] = [{"id": "3", "timestamp": "2026-11-20T11:00:00+0000"}]
    assert pick_candidate(old, SENT, 120) is None
    junk: list[object] = [
        {"id": "4", "timestamp": "not a date"},
        {"id": "5"},
        "text",
        {"id": "6", "timestamp": 5},
    ]
    assert pick_candidate(junk, SENT, 120) is None
    assert pick_candidate([*junk, *rows], SENT, 120) == "1"


async def test_a_container_that_is_not_published_makes_one_read_and_returns_none(
    get_only_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    status = status_route(get_only_graph, CID, [("FINISHED", None)])
    recent = recent_media_route(get_only_graph, [])
    async with publish_rig(tmp_path, canary) as rig:
        assert await reconcile(rig.reader, _job(rig), IG, 120) is None
    assert status.call_count == 1 and recent.call_count == 0


async def test_a_published_container_with_one_recent_item_returns_its_id(
    get_only_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    status_route(get_only_graph, CID, [("PUBLISHED", None)])
    recent = recent_media_route(get_only_graph, [{"id": MID, "timestamp": "2026-11-20T12:00:20+0000"}])
    async with publish_rig(tmp_path, canary) as rig:
        assert await reconcile(rig.reader, _job(rig), IG, 120) == MID
    params = recent.calls[0].request.url.params
    assert params["fields"] == "id,timestamp" and params["limit"] == "5"


async def test_two_candidates_are_ambiguous(
    get_only_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    status_route(get_only_graph, CID, [("PUBLISHED", None)])
    recent_media_route(
        get_only_graph,
        [
            {"id": "1", "timestamp": "2026-11-20T12:00:10+0000"},
            {"id": "2", "timestamp": "2026-11-20T12:00:20+0000"},
        ],
    )
    async with publish_rig(tmp_path, canary) as rig:
        assert await reconcile(rig.reader, _job(rig), IG, 120) is None


async def test_ambiguous_publish_found_in_recent_media_is_reconciled(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None), ("PUBLISHED", None)])
    publish = publish_times_out(fake_graph)
    recent_media_route(fake_graph, [{"id": MID, "timestamp": "2026-11-20T12:00:20+0000"}])
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary, publish_settle_seconds=5) as rig:
        job_id = new_job_id()
        rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.state == "done" and report.media_id == MID
        assert publish.call_count == 1
        assert 5.0 in rig.clock.sleeps  # the settle delay


async def test_a_miss_after_an_ambiguous_publish_stays_unknown_with_the_plain_key(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_times_out(fake_graph)
    async with publish_rig(tmp_path, canary, publish_settle_seconds=5) as rig:
        job_id = new_job_id()
        rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
        with pytest.raises(AmbiguousWriteError):
            await rig.executor.advance(job_id, rig.writer, IMAGE)
        report = await rig.executor.advance(job_id, None, None)
        assert report.state == "unknown" and report.error_key == "write.outcome_unknown"
        assert publish.call_count == 1


async def test_a_later_read_only_advance_reconciles_once_meta_shows_the_post(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None), ("FINISHED", None), ("PUBLISHED", None)])
    publish = publish_times_out(fake_graph)
    recent_media_route(fake_graph, [{"id": MID, "timestamp": "2026-11-20T12:00:20+0000"}])
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary, publish_settle_seconds=5) as rig:
        job_id = new_job_id()
        rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
        with pytest.raises(AmbiguousWriteError):
            await rig.executor.advance(job_id, rig.writer, IMAGE)
        report = await rig.executor.advance(job_id, None, None)  # reads only: no writer given
        assert report.state == "done" and report.media_id == MID and publish.call_count == 1


async def test_error_2207008_with_a_published_container_reconciles(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None), ("PUBLISHED", None)])
    publish = publish_fails(fake_graph, 400, 100, 2207008)
    recent_media_route(fake_graph, [{"id": MID, "timestamp": "2026-11-20T12:00:20+0000"}])
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = new_job_id()
        rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.state == "done" and report.media_id == MID and publish.call_count == 1

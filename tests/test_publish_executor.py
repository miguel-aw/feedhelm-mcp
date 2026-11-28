"""PublishExecutor against a fake Graph: bounded polling, shielded publish, ambiguity -> unknown."""

import json
from pathlib import Path

import anyio
import httpx
import pytest
import respx

from feedhelm_mcp.publish.builder import child_params, image_params
from feedhelm_mcp.publish.executor import ContainerPlan
from feedhelm_mcp.publish.jobs import new_job_id
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from tests.fakes.publish_graph import (
    IG,
    VERSION,
    create_route,
    publish_fails,
    publish_route,
    publish_times_out,
    readback_route,
    status_route,
)
from tests.fakes.publish_rig import PublishRig, publish_rig

URL = "https://media.example.test/a.jpg"
CID = "17910000001"
MID = "17920000001"
IMAGE = ContainerPlan(kind="image", params=image_params(URL, "hello", ai=True), caption="hello", ai=True)


def _new(rig: PublishRig, kind: str = "image", children: int = 0) -> str:
    job_id = new_job_id()
    rig.jobs.create(job_id, "publish_image", kind, "h" * 64, children)  # type: ignore[arg-type]
    return job_id


def _body(route: respx.Route, index: int = 0) -> dict[str, str]:
    raw = route.calls[index].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


async def test_image_happy_path_polls_then_publishes_once(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("IN_PROGRESS", None), ("FINISHED", None)])
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.state == "done" and report.media_id == MID and report.container_id == CID
        assert create.call_count == 1 and publish.call_count == 1
        assert _body(create)["is_ai_generated"] == "true" and _body(publish) == {"creation_id": CID}
        assert rig.clock.sleeps == [3.0, 5.0]  # first poll delay, then the interval
        job = rig.jobs.get(job_id)
        assert job is not None and job.state == "done" and job.media_id == MID


async def test_carousel_children_are_persisted_one_by_one_and_a_crash_resumes(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    calls = {"n": 0}

    def create(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("simulated crash")
        return httpx.Response(200, json={"id": str(17910000000 + calls["n"])})

    route = fake_graph.post(f"/{VERSION}/{IG}/media").mock(side_effect=create)
    status_route(fake_graph, "17910000005", [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    plan = ContainerPlan(
        kind="carousel",
        children=(child_params(URL, "image"), child_params(URL, "image"), child_params(URL, "image")),
        caption="hi",
        ai=True,
    )
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig, "carousel", 3)
        with pytest.raises(RuntimeError):
            await rig.executor.advance(job_id, rig.writer, plan)
        job = rig.jobs.get(job_id)
        assert job is not None and job.child_ids == ("17910000001", "17910000002")
        report = await rig.executor.advance(job_id, rig.writer, plan)
        assert report.state == "done"
        sent = [c.request.content.decode() for c in route.calls]
        # two children, the crashed third attempt, the retried third child, then the parent
        assert len(sent) == 5
        assert "is_ai_generated" not in "".join(sent[:4])
        assert "is_carousel_item=true" in sent[3] and "media_type=CAROUSEL" in sent[4]
        assert "is_ai_generated=true" in sent[4] and "17910000001%2C17910000002%2C17910000004" in sent[4]


async def test_budget_spent_while_in_progress_returns_processing_without_publishing(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("IN_PROGRESS", None)])
    publish = publish_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary, publish_inline_budget_seconds=10) as rig:
        job_id = _new(rig)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.processing is True and report.state == "processing" and report.media_id is None
        assert publish.call_count == 0


@pytest.mark.parametrize(
    ("status", "text", "key"),
    [
        ("ERROR", "Error: 2207026", "fix.publish_video_format"),
        ("EXPIRED", None, "fix.publish_container_expired"),
    ],
)
async def test_container_error_or_expiry_fails_with_a_plain_key(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str, status: str, text: str | None, key: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [(status, text)])
    publish = publish_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.state == "failed" and report.error_key == key
        assert publish.call_count == 0


@pytest.mark.parametrize(
    "outcome",
    ["timeout", "503", "code1", "code2", "code-1"],
)
async def test_ambiguous_publish_is_never_sent_twice_and_reconciles_or_reports_unknown(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str, outcome: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    if outcome == "timeout":
        publish = publish_times_out(fake_graph)
    elif outcome == "503":
        publish = publish_fails(fake_graph, 503, None)
    else:
        publish = publish_fails(fake_graph, 400, int(outcome.removeprefix("code")))
    async with publish_rig(tmp_path, canary, publish_settle_seconds=5) as rig:
        job_id = _new(rig)
        with pytest.raises(AmbiguousWriteError):
            await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert publish.call_count == 1
        job = rig.jobs.get(job_id)
        assert job is not None and job.state == "unknown" and job.publish_sent_at is not None
        # a later advance (continue) never publishes again either
        report = await rig.executor.advance(job_id, None, None)
        assert report.state == "unknown" and report.error_key == "write.outcome_unknown"
        assert publish.call_count == 1


async def test_error_2207008_with_an_expired_container_fails(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None), ("EXPIRED", None)])
    publish = publish_fails(fake_graph, 400, 100, 2207008)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.state == "failed" and report.error_key == "fix.publish_container_expired"
        assert publish.call_count == 1


async def test_cancellation_while_publishing_still_records_the_result(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    entered, release = anyio.Event(), anyio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"id": MID})

    fake_graph.post(f"/{VERSION}/{IG}/media_publish").mock(side_effect=slow)
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig)
        scope = anyio.CancelScope()

        async def run() -> None:
            with scope:
                await rig.executor.advance(job_id, rig.writer, IMAGE)

        async with anyio.create_task_group() as tg:
            tg.start_soon(run)
            await entered.wait()
            scope.cancel()
            release.set()
        job = rig.jobs.get(job_id)
        assert job is not None and job.publish_sent_at is not None and job.media_id == MID


async def test_an_existing_container_is_never_created_again(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig)
        rig.jobs.set_container(job_id, CID)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        assert report.state == "done" and create.call_count == 0


async def test_rows_and_reports_hold_no_secret(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = _new(rig)
        report = await rig.executor.advance(job_id, rig.writer, IMAGE)
        dump = json.dumps(rig.jobs.get(job_id).__dict__, default=str) + repr(report)  # type: ignore[union-attr]
        assert canary not in dump

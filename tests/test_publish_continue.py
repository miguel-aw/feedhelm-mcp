"""continue_publish: finish processing jobs, resume after a restart, never publish twice."""

from pathlib import Path

import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.jobs import new_job_id
from tests.fakes.publish_graph import (
    IG,
    create_route,
    publish_route,
    publish_times_out,
    quota_route,
    readback_route,
    recent_media_route,
    status_route,
)
from tests.fakes.publish_rig import publish_rig
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of

URL = "https://media.example.test/a.jpg"
ARGS = {"image_url": URL, "caption": "Hello", "is_ai_generated": True}
CID = "17910000001"
MID = "17920000001"
SLOW = [("IN_PROGRESS", None)] * 3 + [("FINISHED", None)]


async def _processing_job(router: respx.MockRouter, rig: PublishToolRig) -> str:
    quota_route(router)
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "processing"
    return str(out["job_id"])


async def test_without_a_job_id_it_lists_recent_jobs_and_calls_nobody(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    for _ in range(12):
        rig.jobs.create(new_job_id(), "publish_image", "image", "h" * 64, 0)
    out = data(await rig.call("continue_publish", {}))
    assert out["status"] == "done" and len(out["jobs"]) == 10
    assert set(out["jobs"][0]) == {"job_id", "kind", "state", "media_id", "created_at"}
    assert not fake_graph.calls and rig.audit_events() == []


async def test_an_unknown_job_id_is_a_plain_error(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = PublishToolRig(canary)
    result = await rig.call("continue_publish", {"job_id": "0" * 32})
    assert result.is_error and t("publish.job_not_found", "en") in text_of(result)
    assert (await rig.call("continue_publish", {"job_id": "not-a-job"})).is_error


async def test_a_processing_job_is_finished_without_a_new_container(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, SLOW)
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="Hello")
    rig = PublishToolRig(canary, publish_inline_budget_seconds=10)
    job_id = await _processing_job(fake_graph, rig)
    assert publish.call_count == 0
    out = data(await rig.call("continue_publish", {"job_id": job_id}))
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    assert create.call_count == 1 and publish.call_count == 1
    assert [e["tool"] for e in rig.audit_events()] == [
        "publish_image",
        "publish_image",
        "continue_publish",
        "continue_publish",
    ]


async def test_a_job_still_processing_stays_processing_and_costs_no_audit_entry(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("IN_PROGRESS", None)])
    publish = publish_route(fake_graph, MID)
    rig = PublishToolRig(canary, publish_inline_budget_seconds=10)
    job_id = await _processing_job(fake_graph, rig)
    before = len(rig.audit_events())
    out = data(await rig.call("continue_publish", {"job_id": job_id}))
    assert out["status"] == "processing" and publish.call_count == 0
    assert len(rig.audit_events()) == before  # polling is a read, outside the guard


async def test_a_restart_resumes_from_the_persisted_container(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    first = PublishToolRig(canary)
    job_id = new_job_id()
    first.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
    first.jobs.set_container(job_id, CID)  # then the process "died"
    second = PublishToolRig(canary)  # a fresh server over the same state directory
    out = data(await second.call("continue_publish", {"job_id": job_id}))
    assert out["status"] == "done" and out["media_id"] == MID
    assert create.call_count == 0 and publish.call_count == 1


async def test_an_unknown_job_is_reconciled_from_meta_and_never_published_again(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None), ("FINISHED", None), ("PUBLISHED", None)])
    publish = publish_times_out(fake_graph)
    recent_media_route(fake_graph, [{"id": MID, "timestamp": "2026-11-20T12:00:20+0000"}])
    readback_route(fake_graph, MID)
    rig = PublishToolRig(canary)
    first = data(await rig.call("publish_image", ARGS))
    assert first["status"] == "unknown"
    out = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert out["status"] == "done" and out["media_id"] == MID
    assert publish.call_count == 1


async def test_an_unknown_job_that_cannot_be_found_stays_unknown(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_times_out(fake_graph)
    rig = PublishToolRig(canary)
    first = data(await rig.call("publish_image", ARGS))
    out = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert out["status"] == "unknown" and out["message"] == t("publish.unknown_outcome", "en")
    assert publish.call_count == 1


async def test_a_finished_job_returns_its_stored_result_with_no_calls(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    rig = PublishToolRig(canary)
    first = data(await rig.call("publish_image", ARGS))
    calls = len(fake_graph.calls)
    out = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert out["status"] == "duplicate" and out["media_id"] == MID and out["ai_label"] == "true"
    assert len(fake_graph.calls) == calls and publish.call_count == 1


async def test_a_job_without_a_container_is_not_resumable(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = PublishToolRig(canary)
    job_id = new_job_id()
    rig.jobs.create(job_id, "publish_carousel", "carousel", "h" * 64, 3)
    out = data(await rig.call("continue_publish", {"job_id": job_id}))
    assert out["status"] == "failed" and out["message"] == t("publish.job_not_resumable", "en")
    assert not fake_graph.calls


async def test_dry_run_of_continue_shows_the_job_and_posts_nothing(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    job_id = new_job_id()
    rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
    rig.jobs.set_container(job_id, CID)
    out = data(await rig.call("continue_publish", {"job_id": job_id, "dry_run": True}))
    assert out["status"] == "dry_run" and out["preview"]["fields"]["job_id"] == job_id
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


async def test_confirm_mode_applies_to_the_publish_step_of_a_continue(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, SLOW)
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    quota_route(fake_graph)
    rig = PublishToolRig(canary, approval_mode="confirm", publish_inline_budget_seconds=10)
    pending = data(await rig.call("publish_image", ARGS))
    token = rig.token_for(pending["pending_id"])
    processing = data(await rig.call("publish_image", {**ARGS, "confirm_token": token}))
    assert processing["status"] == "processing"
    queued = data(await rig.call("continue_publish", {"job_id": processing["job_id"]}))
    assert queued["status"] == "approval_required" and publish.call_count == 0
    done = data(
        await rig.call(
            "continue_publish",
            {"job_id": processing["job_id"], "confirm_token": rig.token_for(queued["pending_id"])},
        )
    )
    assert done["status"] == "done" and publish.call_count == 1


async def test_the_executor_without_a_writer_stops_at_ready_and_never_posts(
    fake_graph: respx.MockRouter, tmp_path: Path, canary: str
) -> None:
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_route(fake_graph, MID)
    async with publish_rig(tmp_path, canary) as rig:
        job_id = new_job_id()
        rig.jobs.create(job_id, "publish_image", "image", "h" * 64, 0)
        rig.jobs.set_container(job_id, CID)
        report = await rig.executor.advance(job_id, None, None)
        assert report.ready is True and report.media_id is None and publish.call_count == 0
    assert IG

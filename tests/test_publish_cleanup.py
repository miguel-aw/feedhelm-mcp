"""Cleanup of the uploaded object: only after a verified publish, never retried, never for open jobs."""

from pathlib import Path

import pytest
import respx

from feedhelm_mcp.i18n.catalog import MESSAGES, t
from tests.fakes.mp4_builder import Spec, build_mp4
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    publish_times_out,
    quota_route,
    readback_route,
    recent_media_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data

CID = "17910000001"
MID = "17920000001"
CAPTION = "A reel from my laptop"
SLOW = [("IN_PROGRESS", None)] * 3 + [("FINISHED", None)]


@pytest.fixture
def video() -> Path:
    path = Path.home() / "clip.mp4"
    path.write_bytes(build_mp4(Spec()))
    return path


def _rig(canary: str, video: Path, **kw: object) -> tuple[PublishToolRig, FakeObjectStore, HeadRecorder]:
    store = FakeObjectStore()
    head = HeadRecorder(length=video.stat().st_size)
    return PublishToolRig(canary, make_ports(store, Path.home(), head), **kw), store, head


def _args(video: Path) -> dict[str, object]:
    return {"file_path": str(video), "caption": CAPTION, "is_ai_generated": True}


def _happy(router: respx.MockRouter, statuses: list[tuple[str, str | None]] | None = None) -> None:
    quota_route(router)
    create_route(router, [CID])
    status_route(router, CID, statuses or [("FINISHED", None)])
    publish_route(router, MID)
    readback_route(router, MID, caption=CAPTION, media_product_type="REELS")


async def test_a_verified_publish_deletes_the_uploaded_object_once(
    canary: str, video: Path, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    rig, store, _ = _rig(canary, video)
    seen_states: list[str] = []

    def at_delete(key: str) -> None:
        job = rig.jobs.list_recent(1)[0]
        seen_states.append(job.state)
        assert job.object_key == key

    store.on_delete = at_delete
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "done"
    assert store.deletes == [store.puts[0].key] and store.delete_calls == 1
    assert seen_states == ["verified"]  # never before the read-back proved the post
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.state == "done"
    assert out["warnings"] == []


async def test_delete_after_publish_off_keeps_the_file_and_says_so(
    canary: str, video: Path, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    rig, store, _ = _rig(canary, video, media_delete_after_publish=False)
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "done" and store.delete_calls == 0
    assert t("publish.bucket_file_kept", "en") in out["warnings"]
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.state == "done"


async def test_a_delete_failure_is_a_warning_and_is_not_retried(
    canary: str, video: Path, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    rig, store, _ = _rig(canary, video)
    store.fail_delete = True
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "done" and out["media_id"] == MID
    assert store.delete_calls == 1
    assert t("publish.bucket_delete_failed", "en") in out["warnings"]
    assert "1 day" in t("publish.bucket_delete_failed", "en")
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.state == "done"


async def test_a_failed_job_never_deletes(canary: str, video: Path, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    rig, store, head = _rig(canary, video)
    head.status = 403
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "failed" and store.delete_calls == 0


async def test_an_unknown_job_never_deletes_until_it_is_reconciled(
    canary: str, video: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None), ("FINISHED", None), ("PUBLISHED", None)])
    publish = publish_times_out(fake_graph)
    recent_media_route(fake_graph, [{"id": MID, "timestamp": "2026-11-20T12:00:20+0000"}])
    readback_route(fake_graph, MID, caption=CAPTION, media_product_type="REELS")
    rig, store, _ = _rig(canary, video)
    first = data(await rig.call("publish_reel_file", _args(video)))
    assert first["status"] == "unknown" and store.delete_calls == 0
    out = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert out["status"] == "done" and publish.call_count == 1
    assert store.delete_calls == 1 and store.deletes == [store.puts[0].key]


async def test_a_processing_job_waits_and_continue_runs_cleanup_once(
    canary: str, video: Path, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph, SLOW)
    rig, store, _ = _rig(canary, video, publish_inline_budget_seconds=10)
    first = data(await rig.call("publish_reel_file", _args(video)))
    assert first["status"] == "processing" and store.delete_calls == 0
    out = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert out["status"] == "done" and out["media_id"] == MID
    assert store.delete_calls == 1 and store.deletes == [store.puts[0].key]
    again = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert again["status"] == "duplicate" and store.delete_calls == 1


async def test_image_jobs_never_touch_the_bucket(
    canary: str, video: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="Hello")
    rig, store, _ = _rig(canary, video)
    out = data(
        await rig.call(
            "publish_image",
            {"image_url": "https://media.example.test/a.jpg", "caption": "Hello", "is_ai_generated": True},
        )
    )
    assert out["status"] == "done" and store.delete_calls == 0 and store.puts == []


def test_lifecycle_guidance_exists_in_both_languages() -> None:
    entry = MESSAGES["publish.bucket_lifecycle_tip"]
    assert "1 day" in entry["en"] and "1 dia" in entry["pt-BR"]

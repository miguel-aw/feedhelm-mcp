"""Replay: a stored row becomes the approved Phase 6 request again, with run-time checks."""

import hashlib
from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.executor import PublishFailedError
from feedhelm_mcp.publish.file_upload import KEY_FILE_CHANGED
from feedhelm_mcp.publish.flow import JobKind
from feedhelm_mcp.runner.replay import ReplayContext, replay_request
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.scheduling.model import ReplayTool, ScheduledItem, ScheduleState
from feedhelm_mcp.scheduling.spool import spool_dir
from feedhelm_mcp.tools.publish_requests import build_image_request
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.publish_rig import publish_rig
from tests.fakes.resolver import FakeResolver

PUBLIC = {"media.example.test": ["93.184.216.34"]}
PRIVATE = {"media.example.test": ["10.0.0.5"]}
SID = "c" * 32
VIDEO = b"clip" * 64
SHA = hashlib.sha256(VIDEO).hexdigest()
IMAGE_ARGS: dict[str, Any] = {
    "image_url": "https://media.example.test/a.jpg",
    "caption": "Hello",
    "is_ai_generated": True,
    "alt_text": None,
}
CAROUSEL_ARGS: dict[str, Any] = {
    "items": [
        {"url": "https://media.example.test/a.jpg", "kind": "image", "alt_text": None},
        {"url": "https://media.example.test/b.mp4", "kind": "video", "alt_text": None},
    ],
    "caption": "c",
    "is_ai_generated": False,
}
REEL_ARGS: dict[str, Any] = {
    "video_url": "https://media.example.test/r.mp4",
    "caption": "c",
    "is_ai_generated": True,
    "share_to_feed": True,
    "thumb_offset_ms": None,
}
FILE_ARGS: dict[str, Any] = {
    "file_sha256": SHA,
    "file_size": len(VIDEO),
    "file_ext": ".mp4",
    "caption": "c",
    "is_ai_generated": True,
    "share_to_feed": True,
}


def _item(tool: ReplayTool, kind: JobKind, args: dict[str, Any], spool: str | None = None) -> ScheduledItem:
    return ScheduledItem(
        schedule_id=SID, replay_tool=tool, kind=kind, args=args,
        payload_hash=canonical_hash(tool, args), request_key="k", scheduled_at=0.0, display_tz="UTC",
        state=ScheduleState.RUNNING, ig_user_id="1", after_untrusted_read=False, spool_name=spool,
        job_id=None, attempts=1, media_id=None, error_key=None, late_seconds=None, created_at=0.0,
        updated_at=0.0, claimed_at=None, finished_at=None, reported_at=None,
    )  # fmt: skip


def _ctx(
    tmp_path: Path, hosts: dict[str, list[str]] | None = None, **ports: Any
) -> tuple[ReplayContext, FakeObjectStore, HeadRecorder]:
    store = FakeObjectStore()
    head = HeadRecorder()
    state = tmp_path / "st"
    state.mkdir(exist_ok=True)
    file_ports = make_ports(store, tmp_path, head, **ports)
    ctx = ReplayContext(
        settings=Settings(),
        state_dir=state,
        resolver=FakeResolver(PUBLIC if hosts is None else hosts),
        file_ports=file_ports,
        resumable_uploader=None,
    )
    return ctx, store, head


def _spool_video(ctx: ReplayContext, data: bytes = VIDEO) -> str:
    name = f"{SID}.mp4"
    (spool_dir(ctx.state_dir) / name).write_bytes(data)
    return name


async def test_image_replay_equals_the_tool_request_and_never_fetches(
    tmp_path: Path, fake_graph: respx.MockRouter
) -> None:
    ctx, _, _ = _ctx(tmp_path)
    got = await replay_request(_item("publish_image", "image", IMAGE_ARGS), ctx)
    assert not isinstance(got, str)
    assert got.args == build_image_request(IMAGE_ARGS).args
    assert got.plan.params == build_image_request(IMAGE_ARGS).plan.params
    assert ctx.resolver.asked == ["media.example.test"]  # type: ignore[attr-defined]
    assert not fake_graph.calls


async def test_carousel_and_reel_url_replay_check_every_url(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path)
    carousel = await replay_request(_item("publish_carousel", "carousel", CAROUSEL_ARGS), ctx)
    reel = await replay_request(_item("publish_reel", "reel_url", REEL_ARGS), ctx)
    assert not isinstance(carousel, str) and carousel.expected_children == 2
    assert not isinstance(reel, str) and reel.kind == "reel_url"
    assert len(ctx.resolver.asked) == 3  # type: ignore[attr-defined]


async def test_a_url_that_turned_private_fails_and_sends_nothing(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path, PRIVATE)
    got = await replay_request(_item("publish_image", "image", IMAGE_ARGS), ctx)
    assert got == "sched.url_now_unsafe"


async def test_a_changed_payload_is_refused_first(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path)
    item = _item("publish_image", "image", IMAGE_ARGS)
    tampered = ScheduledItem(**{**item.__dict__, "args": {**IMAGE_ARGS, "caption": "Other"}})
    assert await replay_request(tampered, ctx) == "sched.content_changed"
    assert ctx.resolver.asked == []  # type: ignore[attr-defined]


async def test_reel_file_replay_uploads_the_spool_copy(tmp_path: Path) -> None:
    ctx, store, head = _ctx(tmp_path)
    name = _spool_video(ctx)
    got = await replay_request(_item("publish_reel_file", "reel_file", FILE_ARGS, name), ctx)
    assert not isinstance(got, str) and got.uploader is not None and got.urls == ()
    head.length = len(VIDEO)
    (tmp_path / "rig").mkdir(exist_ok=True)
    async with publish_rig(tmp_path / "rig", "canary-value-123456") as rig:
        rig.jobs.create("d" * 32, "publish_reel_file", "reel_file", "h" * 64, 0)
        job = rig.jobs.get("d" * 32)
        assert job is not None
        await got.uploader(job)
    assert len(store.puts) == 1 and store.puts[0].size == len(VIDEO)


async def test_a_swapped_spool_file_fails_at_upload_and_uploads_nothing(tmp_path: Path) -> None:
    ctx, store, _ = _ctx(tmp_path)
    name = _spool_video(ctx, b"other-bytes" * 10)
    got = await replay_request(_item("publish_reel_file", "reel_file", FILE_ARGS, name), ctx)
    assert not isinstance(got, str) and got.uploader is not None
    (tmp_path / "rig").mkdir(exist_ok=True)
    async with publish_rig(tmp_path / "rig", "canary-value-123456") as rig:
        rig.jobs.create("d" * 32, "publish_reel_file", "reel_file", "h" * 64, 0)
        job = rig.jobs.get("d" * 32)
        assert job is not None
        with pytest.raises(PublishFailedError) as raised:
            await got.uploader(job)
    assert raised.value.hint_key == KEY_FILE_CHANGED and store.puts == []


async def test_a_missing_spool_file_is_a_plain_problem(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path)
    got = await replay_request(_item("publish_reel_file", "reel_file", FILE_ARGS, f"{SID}.mp4"), ctx)
    assert got == "sched.spool_missing"
    none = await replay_request(_item("publish_reel_file", "reel_file", FILE_ARGS, None), ctx)
    assert none == "sched.spool_missing"


async def test_a_bucket_that_is_gone_gives_the_phase_six_key(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path, env={})
    name = _spool_video(ctx)
    got = await replay_request(_item("publish_reel_file", "reel_file", FILE_ARGS, name), ctx)
    assert got == "publish.bucket_not_configured"


async def test_the_s3_extra_missing_gives_its_key(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path, extra_installed=False)
    name = _spool_video(ctx)
    got = await replay_request(_item("publish_reel_file", "reel_file", FILE_ARGS, name), ctx)
    assert got == "publish.s3_extra_missing"


async def test_resumable_replay_needs_the_route_still_allowed(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path)
    name = _spool_video(ctx)
    args = {**FILE_ARGS, "route": "resumable"}
    got = await replay_request(_item("publish_reel_file", "reel_resumable", args, name), ctx)
    assert got == "publish.resumable_off"


async def test_resumable_replay_builds_the_resumable_uploader(tmp_path: Path) -> None:
    ctx, _, _ = _ctx(tmp_path)
    name = _spool_video(ctx)
    settings = Settings(
        reels_upload_route="resumable",
        experimental_resumable_upload=True,
        graph_host="graph.facebook.com",
    )
    live = ReplayContext(
        settings=settings,
        state_dir=ctx.state_dir,
        resolver=ctx.resolver,
        file_ports=ctx.file_ports,
        resumable_uploader=lambda: object(),  # type: ignore[arg-type,return-value]
    )
    args = {**FILE_ARGS, "route": "resumable"}
    got = await replay_request(_item("publish_reel_file", "reel_resumable", args, name), live)
    assert not isinstance(got, str) and got.kind == "reel_resumable" and got.uploader is not None

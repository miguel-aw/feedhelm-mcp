"""publish_reel_file: local path to a Reel through the person's bucket, against fakes only."""

import json
import re
import sqlite3
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.redact.logging import QUIET_LOGGERS
from feedhelm_mcp.redact.redactor import REDACTED
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.store import SAFETY_DB_NAME
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE
from tests.fakes.mp4_builder import Spec, build_mp4
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import BUCKET_VALUES, HeadRecorder, bucket_env, make_ports
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of
from tests.fakes.rupload import Recorder

CID = "17910000001"
MID = "17920000001"
NAME = "my-private-clip.mp4"
CAPTION = "A reel from my laptop"
KEY_RE = re.compile(r"^feedhelm/[0-9a-f]{32}\.mp4$")


def _size(path: Path) -> int:
    return path.stat().st_size


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def _read(path: Path) -> bytes:
    return path.read_bytes()


def _read_text(path: Path) -> str:
    return path.read_text()


@pytest.fixture
def home() -> Path:
    return Path.home()


@pytest.fixture
def video(home: Path) -> Path:
    path = home / NAME
    path.write_bytes(build_mp4(Spec()))
    return path


def _rig(canary: str, home: Path, video_size: int | None = None, **kw: object):
    store = FakeObjectStore()
    head = HeadRecorder(length=video_size)
    ports = make_ports(store, home, head, env=kw.pop("env", None), extra_installed=kw.pop("extra", True))  # type: ignore[arg-type]
    rig = PublishToolRig(canary, ports, **kw)
    return rig, store, head


def _args(video: Path, **extra: object) -> dict[str, object]:
    return {"file_path": str(video), "caption": CAPTION, "is_ai_generated": True, **extra}


def _form(route: respx.Route, index: int = 0) -> dict[str, str]:
    raw = route.calls[index].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


def _happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption=CAPTION, media_product_type="REELS")
    return create, publish


async def test_tool_is_listed_only_with_the_capability_and_labelled(canary: str, home: Path) -> None:
    rig, *_ = _rig(canary, home)
    off, *_ = _rig(canary, home, write_capabilities=[])
    tools = {t_.name: t_ for t_ in await rig.tools()}
    assert "publish_reel_file" in tools and "publish_reel_file" not in {t_.name for t_ in await off.tools()}
    tool = tools["publish_reel_file"]
    assert EXPERIMENTAL_TITLE not in (tool.title or "") and EXPERIMENTAL not in (tool.description or "")
    assert {"file_path", "is_ai_generated"} <= set(tool.input_schema["required"])
    assert "default" not in tool.input_schema["properties"]["is_ai_generated"]
    assert tool.input_schema["properties"]["file_path"]["maxLength"] == 1024


async def test_bucket_not_configured_touches_nothing(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    rig, store, head = _rig(canary, home, env={})
    result = await rig.call(
        "publish_reel_file", {"file_path": str(home / "does-not-exist.mp4"), "is_ai_generated": True}
    )
    assert result.is_error and t("publish.bucket_not_configured", "en") in text_of(result)
    assert not fake_graph.calls and store.puts == [] and head.requests == []


async def test_partial_bucket_is_the_same_plain_refusal(canary: str, home: Path, video: Path) -> None:
    rig, *_ = _rig(canary, home, env=bucket_env(s3_bucket=None))
    result = await rig.call("publish_reel_file", _args(video))
    assert result.is_error and t("publish.bucket_not_configured", "en") in text_of(result)


async def test_missing_s3_extra_is_a_plain_refusal(canary: str, home: Path, video: Path) -> None:
    rig, *_ = _rig(canary, home, extra=False)
    result = await rig.call("publish_reel_file", _args(video))
    assert result.is_error and t("publish.s3_extra_missing", "en") in text_of(result)


async def test_video_problems_list_the_fixes(canary: str, home: Path) -> None:
    short = home / "short.mp4"
    _write(short, build_mp4(Spec(seconds=1)))
    rig, store, _ = _rig(canary, home)
    result = await rig.call("publish_reel_file", _args(short))
    assert result.is_error and t("publish.video_too_short", "en") in text_of(result)
    assert store.puts == [] and str(home) not in text_of(result) and "short.mp4" not in text_of(result)


@pytest.mark.parametrize("case", ["missing", "outside", "wrong_type"])
async def test_file_problems_are_plain_and_never_echo_the_path(
    canary: str, home: Path, tmp_path: Path, case: str
) -> None:
    outside = tmp_path / "elsewhere-folder"
    outside.mkdir()
    (outside / "o.mp4").write_bytes(build_mp4(Spec()))
    (home / "x.avi").write_bytes(build_mp4(Spec()))
    path = {"missing": home / "gone.mp4", "outside": outside / "o.mp4", "wrong_type": home / "x.avi"}[case]
    key = {
        "missing": "publish.file_not_found",
        "outside": "publish.file_outside_allowed",
        "wrong_type": "publish.file_wrong_type",
    }[case]
    rig, store, _ = _rig(canary, home)
    result = await rig.call("publish_reel_file", _args(path))
    text = text_of(result)
    assert result.is_error and t(key, "en") in text
    assert "elsewhere-folder" not in text and str(home) not in text and store.puts == []


async def test_dry_run_shows_facts_destination_and_quota_with_no_upload(
    canary: str, home: Path, video: Path, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph, usage=3, total=50)
    rig, store, head = _rig(canary, home)
    out = data(await rig.call("publish_reel_file", _args(video, dry_run=True)))
    fields = out["preview"]["fields"]
    assert out["status"] == "dry_run"
    assert fields["duration_s"] == 10 and fields["width"] == 1080 and fields["height"] == 1920
    assert fields["fps"] == 30 and fields["video_codec"] and fields["audio"] != "none"
    assert (
        fields["size"].endswith(("bytes", "KB", "MB"))
        and fields["aspect"]
        and fields["warnings"] == []
        and fields["not_checked"]
    )
    assert fields["bucket_label"] == "your bucket"
    assert fields["key_pattern"] == "feedhelm/<random name chosen at upload>.mp4"
    assert fields["public_url"] == f"{REDACTED}/feedhelm/<random name chosen at upload>.mp4"
    assert fields["caption_chars"] == len(CAPTION) and fields["is_ai_generated"] is True
    assert fields["quota_used"] == 3 and fields["quota_total"] == 50
    assert store.puts == [] and store.deletes == [] and head.requests == []
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


async def test_dry_run_of_a_silent_video_says_none(
    canary: str, home: Path, get_only_graph: respx.MockRouter
) -> None:
    silent = home / "silent.mp4"
    _write(silent, build_mp4(Spec(audio=None)))
    quota_route(get_only_graph)
    rig, *_ = _rig(canary, home)
    out = data(await rig.call("publish_reel_file", _args(silent, dry_run=True)))
    assert out["preview"]["fields"]["audio"] == "none"


async def test_execute_uploads_checks_the_public_url_and_publishes(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig, store, head = _rig(canary, home, _size(video))
    out = data(await rig.call("publish_reel_file", _args(video, share_to_feed=False)))
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    assert len(store.puts) == 1
    put = store.puts[0]
    assert KEY_RE.match(put.key) and put.content_type == "video/mp4" and put.size == _size(video)
    assert NAME not in put.key
    assert len(head.requests) == 1 and head.requests[0].method == "HEAD"
    assert str(head.requests[0].url) == f"https://media.example.test/pub/{put.key}"
    assert "authorization" not in {k.lower() for k in head.requests[0].headers}
    body = _form(create)
    assert body["media_type"] == "REELS" and body["is_ai_generated"] == "true"
    assert body["share_to_feed"] == "false"
    assert body["video_url"] == "https%3A%2F%2Fmedia.example.test%2Fpub%2F" + put.key.replace("/", "%2F")
    assert create.call_count == 1 and publish.call_count == 1
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.kind == "reel_file" and job.object_key == put.key
    assert job.public_url_masked == f"{REDACTED}/{put.key}"


async def test_mov_files_upload_as_quicktime(canary: str, home: Path, fake_graph: respx.MockRouter) -> None:
    mov = home / "clip.mov"
    _write(mov, build_mp4(Spec(brand=b"qt  ")))
    _happy(fake_graph)
    rig, store, _ = _rig(canary, home, _size(mov))
    out = data(await rig.call("publish_reel_file", _args(mov)))
    assert out["status"] == "done"
    assert store.puts[0].content_type == "video/quicktime" and store.puts[0].key.endswith(".mov")


async def test_public_check_failure_stops_before_any_container(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    rig, store, head = _rig(canary, home, _size(video))
    head.status = 404
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "failed"
    assert t("publish.public_url_not_public", "en") in out["message"]
    assert t("publish.bucket_leftover_note", "en") in out["message"]
    assert create.call_count == 0 and len(store.puts) == 1 and store.deletes == []
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.state == "failed" and job.container_id is None


async def test_upload_failure_fails_the_job_without_a_container(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    rig, store, head = _rig(canary, home, _size(video))
    store.fail_put = True
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "failed" and t("publish.bucket_upload_failed", "en") in out["message"]
    assert create.call_count == 0 and head.requests == []


async def test_a_file_that_changes_after_hashing_is_refused_before_any_upload(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    store = FakeObjectStore()
    head = HeadRecorder(length=_size(video))
    ports = make_ports(store, home, head)

    def swap(config: object) -> FakeObjectStore:
        video.write_bytes(build_mp4(Spec(seconds=11)))  # the file changes while the job runs
        return store

    ports = type(ports)(
        load_bucket=ports.load_bucket,
        store_factory=swap,
        extra_installed=ports.extra_installed,
        home=ports.home,
        head_transport=ports.head_transport,
    )
    rig = PublishToolRig(canary, ports)
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "failed" and t("publish.file_changed", "en") in out["message"]
    assert store.puts == [] and create.call_count == 0 and head.requests == []


async def test_repeating_the_same_file_is_a_duplicate(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig, store, _ = _rig(canary, home, _size(video))
    first = data(await rig.call("publish_reel_file", _args(video)))
    second = data(await rig.call("publish_reel_file", _args(video)))
    assert first["status"] == "done" and second["status"] == "duplicate"
    assert len(store.puts) == 1 and create.call_count == 1 and publish.call_count == 1


async def test_confirm_mode_token_is_bound_to_the_file_content(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig, store, _ = _rig(canary, home, _size(video), approval_mode="confirm")
    pending = data(await rig.call("publish_reel_file", _args(video)))
    assert pending["status"] == "approval_required" and store.puts == []
    token = rig.token_for(pending["pending_id"])
    # One byte changes: the content hash differs, so the old approval does not cover it.
    raw = bytearray(_read(video))
    raw[-1] ^= 1
    _write(video, bytes(raw))
    rejected = await rig.call("publish_reel_file", {**_args(video), "confirm_token": token})
    assert store.puts == [] and create.call_count == 0 and publish.call_count == 0
    assert rejected.is_error or data(rejected)["status"] != "done"
    # Restore the approved content and the same token works once.
    raw[-1] ^= 1
    _write(video, bytes(raw))
    done = data(await rig.call("publish_reel_file", {**_args(video), "confirm_token": token}))
    assert done["status"] == "done" and len(store.puts) == 1


async def test_nothing_secret_or_local_leaks_anywhere(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    for noisy in QUIET_LOGGERS:  # production setup_logging keeps the HTTP client quiet (it logs URLs)
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _happy(fake_graph)
    rig, _store, _ = _rig(canary, home, _size(video))
    await rig.call("publish_reel_file", _args(video, dry_run=True))
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "done"
    audit = _read_text(state_dir() / AUDIT_FILE_NAME)
    db = sqlite3.connect(state_dir() / SAFETY_DB_NAME)
    dump = "\n".join(db.iterdump())
    db.close()
    everything = "\n".join([*rig.seen, audit, dump, caplog.text])
    assert audit, "the audit file should exist"
    for secret in (*BUCKET_VALUES.values(), "media.example.test", NAME, str(home), canary):
        assert secret not in everything, secret
    events = rig.audit_events()
    assert events and all("file_path" not in json.dumps(e) for e in events)


async def test_pt_br_messages(canary: str, home: Path, tmp_path: Path) -> None:
    rig, *_ = _rig(canary, home, env={}, lang="pt-BR")
    result = await rig.call("publish_reel_file", {"file_path": str(home / "x.mp4"), "is_ai_generated": True})
    assert result.is_error and t("publish.bucket_not_configured", "pt-BR") in text_of(result)


# -- Route B (resumable, EXPERIMENTAL, off by default) ---------------------------------------

ROUTE_B = {"reels_upload_route": "resumable", "experimental_resumable_upload": True}


def _rig_b(canary: str, home: Path, rec: Recorder | None = None, **kw: object):
    rec = rec or Recorder()
    rig, store, head = _rig(canary, home, rupload_transport=rec, **{**ROUTE_B, **kw})
    return rig, store, head, rec


async def test_default_settings_never_touch_rupload(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    rec = Recorder()
    rig, store, _ = _rig(canary, home, _size(video), rupload_transport=rec)
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "done" and rec.requests == [] and len(store.puts) == 1


@pytest.mark.parametrize(
    ("override", "key"),
    [
        ({"experimental_resumable_upload": False}, "publish.resumable_needs_flag"),
        ({"graph_host": "graph.instagram.com"}, "publish.resumable_needs_facebook_login"),
    ],
)
async def test_route_b_refused_without_flag_or_on_instagram_login(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter, override: dict[str, object], key: str
) -> None:
    rig, store, head, rec = _rig_b(canary, home, **override)
    result = await rig.call("publish_reel_file", _args(video))
    assert result.is_error and t(key, "en") in text_of(result)
    assert not fake_graph.calls and store.puts == [] and rec.requests == [] and head.requests == []


async def test_route_b_publishes_without_a_bucket(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig, store, head, rec = _rig_b(canary, home, env={})
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    body = _form(create)
    assert body["upload_type"] == "resumable" and body["media_type"] == "REELS"
    assert body["is_ai_generated"] == "true" and "video_url" not in body
    assert len(rec.requests) == 1
    req = rec.requests[0]
    assert req.url.host == "rupload.facebook.com" and req.url.path.endswith(f"/{CID}")
    assert req.headers["authorization"] == f"OAuth {canary}" and req.headers["file_size"] == str(_size(video))
    assert store.puts == [] and head.requests == [] and create.call_count == 1 and publish.call_count == 1
    assert t("publish.resumable_unverified", "en") in out["warnings"]
    job = rig.jobs.get(out["job_id"])
    assert job is not None and job.kind == "reel_resumable" and job.object_key is None


async def test_route_b_upload_failure_fails_without_publishing(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    publish = publish_route(fake_graph, MID)
    rig, _, _, rec = _rig_b(canary, home, Recorder(status=500))
    out = data(await rig.call("publish_reel_file", _args(video)))
    assert out["status"] == "failed" and t("publish.resumable_upload_failed", "en") in out["message"]
    assert len(rec.requests) == 1 and create.call_count == 1 and publish.call_count == 0
    assert canary not in text_of_all(rig)


def text_of_all(rig: PublishToolRig) -> str:
    return "".join(rig.seen)


async def test_route_b_dry_run_shows_route_and_no_bucket_fields(
    canary: str, home: Path, video: Path, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph)
    rig, store, _, rec = _rig_b(canary, home)
    out = data(await rig.call("publish_reel_file", _args(video, dry_run=True)))
    fields = out["preview"]["fields"]
    assert out["status"] == "dry_run" and fields["route"] == "resumable (experimental)"
    assert "UNVERIFIED" in fields["route_note"]
    assert not {"bucket_label", "key_pattern", "public_url"} & set(fields)
    assert store.puts == [] and rec.requests == [] and get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


async def test_canary_token_only_reaches_rupload_or_graph(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph)
    rig, _, head, rec = _rig_b(canary, home)
    await rig.call("publish_reel_file", _args(video))
    hosts = {r.url.host for r in rec.requests} | {r.url.host for r in head.requests}
    assert hosts <= {"rupload.facebook.com"}
    assert {c.request.url.host for c in fake_graph.calls} == {"graph.facebook.com"}
    assert str(home) not in "".join(rig.seen)


async def test_description_carries_the_unverified_route_note(canary: str, home: Path) -> None:
    rig, *_ = _rig(canary, home)
    tool = {t_.name: t_ for t_ in await rig.tools()}["publish_reel_file"]
    assert "UNVERIFIED" in (tool.description or "")

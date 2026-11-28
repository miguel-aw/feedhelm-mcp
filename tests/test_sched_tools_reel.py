"""schedule_reel: a public video link or a local file, queued safely; the spool copy is the approved file."""

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.scheduling import spool as spool_module
from feedhelm_mcp.scheduling.spool import SpoolError
from feedhelm_mcp.tools import schedule_run
from tests.fakes.mp4_builder import Spec, build_mp4
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
from tests.fakes.schedule_tool_rig import ScheduleToolRig, data, text_of

VIDEO_URL = "https://media.example.test/clip.mp4"
CAPTION = "A reel caption for the test"
WHEN = "2026-11-21T09:00"
NAME = "my-private-clip.mp4"


def _size(path: Path) -> int:
    return path.stat().st_size


def _mode(path: Path) -> int:
    return os.stat(path).st_mode & 0o777


def _bytes(path: Path) -> bytes:
    return path.read_bytes()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture
def home() -> Path:
    return Path.home()


@pytest.fixture
def video(home: Path) -> Path:
    path = home / NAME
    path.write_bytes(build_mp4(Spec()))
    return path


def _rig(canary: str, home: Path, **kw: Any) -> ScheduleToolRig:
    ports = make_ports(FakeObjectStore(), home, HeadRecorder(), env=kw.pop("env", None))
    return ScheduleToolRig(canary, ports, **kw)


def _file_args(video: Path, **extra: Any) -> dict[str, Any]:
    return {"publish_at": WHEN, "file_path": str(video), "caption": CAPTION, "is_ai_generated": True, **extra}


def _url_args(**extra: Any) -> dict[str, Any]:
    return {"publish_at": WHEN, "video_url": VIDEO_URL, "caption": CAPTION, "is_ai_generated": True, **extra}


async def test_exactly_one_of_video_url_and_file_path(canary: str, home: Path, video: Path) -> None:
    rig = _rig(canary, home)
    for args in (
        {**_url_args(), "file_path": str(video)},
        {"publish_at": WHEN, "is_ai_generated": True},
    ):
        result = await rig.call("schedule_reel", args)
        assert result.is_error and t("sched.need_one_video_source", "en") in text_of(result)
    assert rig.rows() == []


async def test_a_video_link_is_queued_like_publish_reel(canary: str, home: Path) -> None:
    rig = _rig(canary, home)
    out = data(await rig.call("schedule_reel", _url_args(thumb_offset_ms=1500)))
    assert out["status"] == "queued" and out["when"].startswith("Saturday, November 21, 09:00")
    (row,) = rig.rows()
    assert row.replay_tool == "publish_reel" and row.kind == "reel_url" and row.spool_name is None
    assert row.args == {
        "video_url": VIDEO_URL,
        "caption": CAPTION,
        "is_ai_generated": True,
        "share_to_feed": True,
        "thumb_offset_ms": 1500,
    }
    assert row.payload_hash == canonical_hash("publish_reel", row.args)
    assert CAPTION not in "".join(rig.seen)


async def test_a_private_video_link_is_refused(canary: str, home: Path) -> None:
    rig = _rig(canary, home)
    result = await rig.call("schedule_reel", _url_args(video_url="https://intranet.example.test/clip.mp4"))
    assert result.is_error and t("publish.url_private_address", "en") in text_of(result)
    assert rig.rows() == []


async def test_a_local_file_is_copied_into_the_spool_and_the_path_is_never_stored(
    canary: str, home: Path, video: Path, fake_graph: respx.MockRouter
) -> None:
    rig = _rig(canary, home)
    out = data(await rig.call("schedule_reel", _file_args(video, share_to_feed=False)))
    assert out["status"] == "queued"
    (row,) = rig.rows()
    sha = _sha(video)
    assert row.replay_tool == "publish_reel_file" and row.kind == "reel_file"
    assert row.args == {
        "file_sha256": sha,
        "file_size": _size(video),
        "file_ext": ".mp4",
        "caption": CAPTION,
        "is_ai_generated": True,
        "share_to_feed": False,
    }
    assert row.payload_hash == canonical_hash("publish_reel_file", row.args)
    assert row.spool_name == f"{row.schedule_id}.mp4"
    copy = state_dir() / "runner" / "spool" / row.spool_name
    assert _bytes(copy) == _bytes(video) and _mode(copy) == 0o600
    everything = "".join(rig.seen) + repr(row) + str(rig.audit_events())
    assert str(home) not in everything and NAME not in everything
    assert not fake_graph.calls


async def test_dry_run_makes_no_spool_copy_and_no_row(canary: str, home: Path, video: Path) -> None:
    rig = _rig(canary, home)
    out = data(await rig.call("schedule_reel", _file_args(video, dry_run=True)))
    assert out["status"] == "dry_run" and out["preview"]["fields"]["duration_s"] == 10
    assert rig.rows() == []
    assert (
        not list((state_dir() / "runner" / "spool").glob("*")) if (state_dir() / "runner").exists() else True
    )


@pytest.mark.parametrize("case", ["missing", "outside", "wrong_type", "symlink"])
async def test_file_problems_are_refused_like_publish_reel_file(
    canary: str, home: Path, tmp_path: Path, case: str
) -> None:
    outside = tmp_path / "elsewhere-folder"
    outside.mkdir()
    (outside / "o.mp4").write_bytes(build_mp4(Spec()))
    (home / "x.avi").write_bytes(build_mp4(Spec()))
    (home / "real.mp4").write_bytes(build_mp4(Spec()))
    (home / "link.mp4").symlink_to(outside / "o.mp4")
    path = {
        "missing": home / "gone.mp4",
        "outside": outside / "o.mp4",
        "wrong_type": home / "x.avi",
        "symlink": home / "link.mp4",
    }[case]
    key = {
        "missing": "publish.file_not_found",
        "outside": "publish.file_outside_allowed",
        "wrong_type": "publish.file_wrong_type",
        "symlink": "publish.file_outside_allowed",
    }[case]
    rig = _rig(canary, home)
    result = await rig.call("schedule_reel", _file_args(path))
    assert result.is_error and t(key, "en") in text_of(result)
    assert "elsewhere-folder" not in text_of(result) and str(home) not in text_of(result)
    assert rig.rows() == []


async def test_bucket_not_configured_is_the_usual_refusal(canary: str, home: Path, video: Path) -> None:
    rig = _rig(canary, home, env={})
    result = await rig.call("schedule_reel", _file_args(video))
    assert result.is_error and t("publish.bucket_not_configured", "en") in text_of(result)
    assert rig.rows() == []


async def test_video_problems_list_the_fixes(canary: str, home: Path) -> None:
    short = home / "short.mp4"
    short.write_bytes(build_mp4(Spec(seconds=1)))
    rig = _rig(canary, home)
    result = await rig.call("schedule_reel", _file_args(short))
    assert result.is_error and t("publish.video_too_short", "en") in text_of(result)


async def test_a_thumbnail_offset_is_for_video_links_only(canary: str, home: Path, video: Path) -> None:
    rig = _rig(canary, home)
    result = await rig.call("schedule_reel", _file_args(video, thumb_offset_ms=500))
    assert result.is_error and t("sched.thumb_url_only", "en") in text_of(result)


async def test_a_full_spool_refuses_and_queues_nothing(canary: str, home: Path, video: Path) -> None:
    rig = _rig(canary, home, schedule_spool_max_mb=1)
    folder = spool_module.spool_dir(state_dir())
    (folder / "filler.bin").write_bytes(b"0" * (1024 * 1024 + 10))
    result = await rig.call("schedule_reel", _file_args(video))
    assert result.is_error and t("sched.spool_full", "en") in text_of(result)
    assert rig.rows() == []
    assert [p.name for p in folder.iterdir()] == ["filler.bin"]


async def test_a_file_that_changed_after_intake_is_refused(
    canary: str, home: Path, video: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def changed(*args: Any, **kwargs: Any) -> Any:
        raise SpoolError("sched.spool_copy_changed")

    monkeypatch.setattr(schedule_run, "copy_into_spool", changed)
    rig = _rig(canary, home)
    result = await rig.call("schedule_reel", _file_args(video))
    assert result.is_error and t("sched.spool_copy_changed", "en") in text_of(result)
    assert rig.rows() == []


async def test_a_repeated_file_request_keeps_one_row_and_one_copy(
    canary: str, home: Path, video: Path
) -> None:
    rig = _rig(canary, home)
    first = data(await rig.call("schedule_reel", _file_args(video)))
    second = data(await rig.call("schedule_reel", _file_args(video)))
    assert second["status"] == "duplicate" and second["schedule_id"] == first["schedule_id"]
    assert len(rig.rows()) == 1
    assert len(list((state_dir() / "runner" / "spool").iterdir())) == 1


async def test_confirm_mode_asks_before_copying(canary: str, home: Path, video: Path) -> None:
    rig = _rig(canary, home, approval_mode="confirm")
    first = data(await rig.call("schedule_reel", _file_args(video)))
    assert first["status"] == "approval_required"
    assert rig.rows() == [] and not (state_dir() / "runner" / "spool").exists()
    token = rig.token_for(first["pending_id"])
    done = data(await rig.call("schedule_reel", _file_args(video, confirm_token=token)))
    assert done["status"] == "queued" and len(rig.rows()) == 1

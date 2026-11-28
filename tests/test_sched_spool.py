"""The private spool: verified 0600 copies, a size cap, no symlinks, no path tricks."""

import hashlib
import os
import stat
from pathlib import Path

import pytest

from feedhelm_mcp.scheduling.spool import (
    SpoolError,
    copy_into_spool,
    delete_spool,
    spool_bytes,
    spool_dir,
)

SID = "a" * 32
DATA = b"video-bytes" * 100
DIGEST = hashlib.sha256(DATA).hexdigest()
BIG = 10**9


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "in" / "clip.mp4"
    src.parent.mkdir(exist_ok=True)
    src.write_bytes(DATA)
    return src


def test_spool_dir_is_under_runner_and_created_private(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    folder = spool_dir(state)
    assert folder == state / "runner" / "spool"
    assert folder.is_dir() and stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_copy_is_private_named_by_id_and_verified(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    copy = copy_into_spool(state, _src(tmp_path), SID, ".mp4", DIGEST, BIG)
    assert copy.name == f"{SID}.mp4" and copy.size == len(DATA)
    target = spool_dir(state) / copy.name
    assert target.read_bytes() == DATA
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert spool_bytes(state) == len(DATA)


def test_a_changed_source_is_refused_and_nothing_is_left(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    with pytest.raises(SpoolError) as raised:
        copy_into_spool(state, _src(tmp_path), SID, ".mp4", "0" * 64, BIG)
    assert raised.value.key == "sched.spool_copy_changed"
    assert list(spool_dir(state).iterdir()) == []


def test_a_full_spool_refuses_and_writes_nothing(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    copy_into_spool(state, _src(tmp_path), SID, ".mp4", DIGEST, BIG)
    with pytest.raises(SpoolError) as raised:
        copy_into_spool(state, _src(tmp_path), "b" * 32, ".mp4", DIGEST, len(DATA) * 2 - 1)
    assert raised.value.key == "sched.spool_full"
    assert [p.name for p in spool_dir(state).iterdir()] == [f"{SID}.mp4"]


def test_a_symlink_at_the_destination_is_refused_and_not_followed(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    os.symlink(victim, spool_dir(state) / f"{SID}.mp4")
    with pytest.raises(SpoolError):
        copy_into_spool(state, _src(tmp_path), SID, ".mp4", DIGEST, BIG)
    assert victim.read_text() == "keep"


@pytest.mark.parametrize("ext", ["/x", "..", ".mp4/../x", "mp4", ""])
def test_a_bad_extension_is_refused(tmp_path: Path, ext: str) -> None:
    state = tmp_path / "st"
    state.mkdir()
    with pytest.raises(SpoolError):
        copy_into_spool(state, _src(tmp_path), SID, ext, DIGEST, BIG)


def test_a_bad_schedule_id_is_refused(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    with pytest.raises(SpoolError):
        copy_into_spool(state, _src(tmp_path), "../escape", ".mp4", DIGEST, BIG)


def test_delete_removes_reports_missing_and_refuses_names(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    copy = copy_into_spool(state, _src(tmp_path), SID, ".mp4", DIGEST, BIG)
    assert delete_spool(state, copy.name) is True
    assert delete_spool(state, copy.name) is False
    for bad in ("../x.mp4", "a/b.mp4", "..", ""):
        with pytest.raises(SpoolError):
            delete_spool(state, bad)


def test_spool_bytes_counts_regular_files_only(tmp_path: Path) -> None:
    state = tmp_path / "st"
    state.mkdir()
    folder = spool_dir(state)
    (folder / "one.mp4").write_bytes(b"1234")
    os.symlink(tmp_path, folder / "link")
    (folder / "sub").mkdir()
    assert spool_bytes(state) == 4

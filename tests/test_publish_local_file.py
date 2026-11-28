"""Local video intake: allowed folders, regular files, size before reading, hash, no path leaks."""

import dataclasses
import hashlib
import os
import stat
from pathlib import Path

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish.limits_table import REELS_LIMITS
from feedhelm_mcp.publish.local_file import (
    LocalProblem,
    LocalVideo,
    effective_allowed_dirs,
    intake_local_video,
)
from tests.fakes.mp4_builder import Spec, build_mp4, write_sparse

DIRNAME = "distinctive-secret-folder-name"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home-dir" / DIRNAME
    path.mkdir(parents=True)
    return path


def _video(folder: Path, name: str = "clip.mp4", spec: Spec | None = None) -> Path:
    path = folder / name
    path.write_bytes(build_mp4(spec or Spec()))
    return path


def _intake(path: str | Path, home: Path, **kwargs: object):
    return intake_local_video(str(path), allowed_dirs=[home], limits=REELS_LIMITS, **kwargs)  # type: ignore[arg-type]


def test_valid_file_gives_facts_hash_size_and_extension(home: Path):
    path = _video(home)
    result = _intake(path, home)
    assert isinstance(result, LocalVideo)
    data = path.read_bytes()
    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert result.size == len(data) and result.ext == ".mp4" and result.is_mov is False
    assert result.facts.width == 1080 and result.verdict.problems == ()
    assert result.resolved_path == path.resolve()


def test_uppercase_and_mov_extensions(home: Path):
    upper = _video(home, "CLIP.MP4")
    assert isinstance(_intake(upper, home), LocalVideo)
    mov = _video(home, "clip.mov", Spec(brand=b"qt  "))
    got = _intake(mov, home)
    assert isinstance(got, LocalVideo) and got.ext == ".mov" and got.is_mov is True


def test_missing_file(home: Path):
    got = _intake(home / "gone.mp4", home)
    assert got == LocalProblem(key="publish.file_not_found")


def test_directory_fifo_and_device_are_not_regular(home: Path):
    (home / "folder.mp4").mkdir()
    assert _intake(home / "folder.mp4", home) == LocalProblem(key="publish.file_not_regular")
    fifo = home / "pipe.mp4"
    os.mkfifo(fifo)
    assert stat.S_ISFIFO(os.stat(fifo).st_mode)
    assert _intake(fifo, home) == LocalProblem(key="publish.file_not_regular")


def test_outside_allowed_folder(home: Path, tmp_path: Path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    outside = _video(other)
    assert _intake(outside, home) == LocalProblem(key="publish.file_outside_allowed")


def test_missing_file_outside_allowed_does_not_reveal_existence(home: Path, tmp_path: Path):
    assert _intake(tmp_path / "nowhere" / "x.mp4", home) == LocalProblem(key="publish.file_outside_allowed")


def test_symlink_out_of_the_allowed_folder_is_refused(home: Path, tmp_path: Path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    target = _video(other)
    link = home / "link.mp4"
    link.symlink_to(target)
    assert _intake(link, home) == LocalProblem(key="publish.file_outside_allowed")


def test_symlink_inside_the_allowed_folder_is_fine(home: Path):
    target = _video(home, "real.mp4")
    link = home / "link.mp4"
    link.symlink_to(target)
    assert isinstance(_intake(link, home), LocalVideo)


def test_dotdot_is_resolved_before_the_check(home: Path, tmp_path: Path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    _video(other, "x.mp4")
    sneaky = home / ".." / ".." / "elsewhere" / "x.mp4"
    assert _intake(sneaky, home) == LocalProblem(key="publish.file_outside_allowed")


def test_sibling_folder_with_shared_prefix_is_outside(home: Path):
    sibling = home.parent / (DIRNAME + "-more")
    sibling.mkdir()
    assert _intake(_video(sibling), home) == LocalProblem(key="publish.file_outside_allowed")


def test_wrong_extension(home: Path):
    path = home / "clip.avi"
    path.write_bytes(build_mp4())
    assert _intake(path, home) == LocalProblem(key="publish.file_wrong_type")


def test_not_an_mp4_even_with_the_right_name(home: Path):
    path = home / "fake.mp4"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 100)
    got = _intake(path, home)
    assert isinstance(got, LocalProblem) and got.key == "publish.video_not_mp4"


def test_too_big_is_refused_from_stat_without_reading(home: Path, monkeypatch: pytest.MonkeyPatch):
    path = home / "big.mp4"
    size = write_sparse(path, Spec(mdat_len=REELS_LIMITS.max_bytes + 10, big_mdat=True))
    assert size > REELS_LIMITS.max_bytes
    opened: list[object] = []
    real_open = Path.open

    def spy(self: Path, *args: object, **kwargs: object):
        opened.append(self)
        return real_open(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "open", spy)
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail("file was opened"))
    assert _intake(path, home) == LocalProblem(key="publish.video_too_big")
    assert opened == []


def test_hash_is_streamed_in_one_mib_chunks(home: Path, monkeypatch: pytest.MonkeyPatch):
    path = home / "mid.mp4"
    write_sparse(path, Spec(mdat_len=3 * 1024 * 1024 + 5, big_mdat=True))
    sizes: list[int] = []
    real_open = open

    class Spy:
        def __init__(self, handle):
            self._h = handle

        def read(self, n: int = -1) -> bytes:
            sizes.append(n)
            return self._h.read(n)

        def seek(self, *a, **k):
            return self._h.seek(*a, **k)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self._h.close()

    monkeypatch.setattr("builtins.open", lambda *a, **k: Spy(real_open(*a, **k)))
    got = _intake(path, home)
    assert isinstance(got, LocalVideo)
    assert max(sizes) <= 1024 * 1024


def test_problems_and_public_views_never_hold_the_path(home: Path):
    video = _intake(_video(home), home)
    assert isinstance(video, LocalVideo)
    assert DIRNAME not in repr(video) and DIRNAME not in str(
        dataclasses.replace(video, resolved_path=Path("/x"))
    )
    public = {k: v for k, v in dataclasses.asdict(video).items() if k != "resolved_path"}
    assert DIRNAME not in repr(public)
    for case in (home / "gone.mp4", home / "x.avi"):
        problem = _intake(case, home)
        assert isinstance(problem, LocalProblem)
        assert DIRNAME not in repr(problem) and DIRNAME not in problem.key


def test_effective_allowed_dirs_defaults_to_home(tmp_path: Path):
    assert effective_allowed_dirs([], tmp_path) == [tmp_path.resolve()]
    extra = tmp_path / "videos"
    extra.mkdir()
    assert effective_allowed_dirs([extra], tmp_path) == [extra.resolve()]


def test_empty_allowlist_allows_nothing(home: Path):
    path = _video(home)
    got = intake_local_video(str(path), allowed_dirs=[], limits=REELS_LIMITS)
    assert got == LocalProblem(key="publish.file_outside_allowed")


def test_tilde_expands_to_home(home: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HOME", str(home))
    _video(home, "tilde.mp4")
    assert isinstance(_intake("~/tilde.mp4", home), LocalVideo)


def test_catalog_keys():
    for key in (
        "publish.file_not_found",
        "publish.file_not_regular",
        "publish.file_outside_allowed",
        "publish.file_wrong_type",
        "publish.file_changed",
    ):
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"]

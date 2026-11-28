"""The bounded MP4/MOV inspector: headers only, hostile files end in a plain problem, never a crash."""

import io
import struct
from pathlib import Path

import pytest

from feedhelm_mcp.publish.mp4 import Mp4Problem, VideoFacts, inspect_mp4
from tests.fakes.mp4_builder import Spec, box, build_mp4, ftyp, write_sparse


def _facts(spec: Spec) -> VideoFacts:
    data = build_mp4(spec)
    result = inspect_mp4(io.BytesIO(data), len(data))
    assert isinstance(result, VideoFacts), result
    return result


def test_a_standard_file_gives_exact_facts() -> None:
    data = build_mp4(Spec())
    facts = inspect_mp4(io.BytesIO(data), len(data))
    assert isinstance(facts, VideoFacts)
    assert (facts.brand, facts.is_mov, facts.moov_first, facts.fragmented) == ("isom", False, True, False)
    assert (facts.width, facts.height, facts.fps, facts.duration_s) == (1080, 1920, 30.0, 10.0)
    assert (facts.video_codec, facts.audio_codec) == ("h264", "aac")
    assert (facts.audio_khz, facts.audio_channels, facts.edit_list_entries) == (44.1, 2, 0)
    assert facts.bitrate_mbps == pytest.approx(len(data) * 8 / 10 / 1e6)


def test_moov_last_is_reported_not_rejected() -> None:
    assert _facts(Spec(moov_first=False)).moov_first is False


def test_fragmented_files_are_flagged() -> None:
    assert _facts(Spec(fragmented=True)).fragmented is True


def test_hevc_mov_and_other_codecs() -> None:
    assert _facts(Spec(video=b"hvc1")).video_codec == "hevc"
    mov = _facts(Spec(brand=b"qt  "))
    assert mov.is_mov is True and mov.brand == "qt"
    assert _facts(Spec(video=b"vp09")).video_codec == "vp09"
    assert _facts(Spec(audio=b".mp3", audio_oti=None)).audio_codec == "mp3"
    assert _facts(Spec(audio_oti=0x6B)).audio_codec == "mp3"
    assert _facts(Spec(audio_rate=96000)).audio_khz == 96.0


def test_no_audio_track_is_a_fact_not_a_problem() -> None:
    facts = _facts(Spec(audio=None))
    assert facts.audio_codec is None and facts.audio_khz is None and facts.audio_channels is None


def test_largesize_boxes_and_version_one_headers() -> None:
    assert _facts(Spec(big_mdat=True, mvhd_version=1)).duration_s == 10.0


def test_edit_list_entries_are_counted() -> None:
    assert _facts(Spec(elst_entries=1)).edit_list_entries == 1
    assert _facts(Spec(elst_entries=2)).edit_list_entries == 2


def test_the_media_payload_is_never_read(tmp_path: Path) -> None:
    path = tmp_path / "big.mp4"
    size = write_sparse(path, Spec(mdat_len=50_000_000))
    assert size > 50_000_000

    class Counting:
        def __init__(self) -> None:
            self.inner = path.open("rb")
            self.read_bytes = 0

        def seek(self, offset: int, whence: int = 0) -> int:
            return self.inner.seek(offset, whence)

        def read(self, size: int = -1) -> bytes:
            data = self.inner.read(size)
            self.read_bytes += len(data)
            return data

    source = Counting()
    facts = inspect_mp4(source, size)
    assert isinstance(facts, VideoFacts) and facts.moov_first is True
    assert source.read_bytes < 64 * 1024
    last = tmp_path / "last.mp4"
    size = write_sparse(last, Spec(mdat_len=50_000_000, moov_first=False))
    source = Counting()
    source.inner = last.open("rb")
    assert isinstance(inspect_mp4(source, size), VideoFacts) and source.read_bytes < 64 * 1024


def _problem(data: bytes) -> str:
    result = inspect_mp4(io.BytesIO(data), len(data))
    assert isinstance(result, Mp4Problem), result
    return result.key


def test_files_that_are_not_mp4_get_a_plain_problem() -> None:
    assert _problem(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64) == "publish.video_not_mp4"
    assert _problem(b"just some text, renamed to .mp4") == "publish.video_not_mp4"
    assert _problem(b"") == "publish.video_not_mp4"
    assert _problem(b"abc") == "publish.video_not_mp4"


def test_a_box_larger_than_the_file_or_its_parent_is_invalid() -> None:
    assert _problem(ftyp() + struct.pack(">I4s", 0xFFFFFF00, b"moov")) == "publish.video_not_valid"
    inner = box(b"trak", struct.pack(">I4s", 5000, b"mdia"))
    assert _problem(ftyp() + box(b"moov", inner)) == "publish.video_not_valid"


def test_a_box_smaller_than_its_header_is_invalid() -> None:
    assert _problem(ftyp() + struct.pack(">I4s", 4, b"free")) == "publish.video_not_valid"


def test_a_truncated_header_is_invalid() -> None:
    assert _problem(ftyp() + b"\x00\x00\x00") == "publish.video_not_valid"
    assert _problem(build_mp4()[:-3]) == "publish.video_not_valid"


def test_too_many_boxes_and_too_deep_nesting_are_invalid() -> None:
    assert _problem(ftyp() + box(b"free") * 5000) == "publish.video_not_valid"
    nested = b""
    for _ in range(12):
        nested = box(b"trak", nested)
    assert _problem(ftyp() + box(b"moov", nested)) == "publish.video_not_valid"


def test_a_file_without_a_moov_box_is_invalid() -> None:
    assert _problem(ftyp() + box(b"mdat", b"\x00" * 16)) == "publish.video_not_valid"


def test_the_inspector_is_pure() -> None:
    source = (
        Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "publish" / "mp4.py"
    ).read_text()
    assert "import os" not in source and "pathlib" not in source and "open(" not in source

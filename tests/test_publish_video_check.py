"""Facts against the limits table: each failure names its fix, warnings never block, silent video passes."""

import dataclasses
import io

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish.limits_table import REELS_LIMITS
from feedhelm_mcp.publish.mp4 import VideoFacts, inspect_mp4
from feedhelm_mcp.publish.video_check import VideoVerdict, check_video
from tests.fakes.mp4_builder import Spec, build_mp4

MB = 1024**2


def facts(**changes: object) -> VideoFacts:
    base = VideoFacts(
        brand="isom",
        is_mov=False,
        moov_first=True,
        fragmented=False,
        duration_s=30.0,
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
        audio_khz=44.1,
        audio_channels=2,
        edit_list_entries=0,
        bitrate_mbps=8.0,
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def verdict(**changes: object) -> VideoVerdict:
    return check_video(facts(**changes), REELS_LIMITS, 20 * MB)


def test_a_good_vertical_video_passes_cleanly() -> None:
    result = verdict()
    assert result.problems == () and result.warnings == ()


def test_not_checked_is_always_honest() -> None:
    assert verdict().not_checked == ("publish.video_not_checked_scan",)


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"moov_first": False}, "publish.video_moov_last"),
        ({"fragmented": True}, "publish.video_fragmented"),
        ({"video_codec": "vp09"}, "publish.video_codec"),
        ({"audio_codec": "mp3"}, "publish.audio_codec"),
        ({"duration_s": 2.0}, "publish.video_too_short"),
        ({"duration_s": 16 * 60.0}, "publish.video_too_long"),
        ({"fps": 61.0}, "publish.video_fps"),
        ({"fps": 22.0}, "publish.video_fps"),
        ({"width": 2000}, "publish.video_too_wide"),
        ({"audio_khz": 96.0}, "publish.audio_rate"),
        ({"audio_channels": 6}, "publish.audio_channels"),
        ({"video_codec": None, "width": None, "height": None, "fps": None}, "publish.video_no_video_track"),
    ],
)
def test_each_problem_has_its_own_key(changes: dict[str, object], key: str) -> None:
    assert key in verdict(**changes).problems


def test_a_file_over_the_size_cap_is_a_problem() -> None:
    assert "publish.video_too_big" in check_video(facts(), REELS_LIMITS, 301 * MB).problems
    assert "publish.video_too_big" not in check_video(facts(), REELS_LIMITS, 300 * MB).problems


@pytest.mark.parametrize(
    ("changes", "key"),
    [
        ({"width": 1920, "height": 1080}, "publish.video_not_vertical"),
        ({"bitrate_mbps": 30.0}, "publish.video_high_bitrate"),
        ({"edit_list_entries": 2}, "publish.video_edit_list"),
    ],
)
def test_warnings_do_not_block(changes: dict[str, object], key: str) -> None:
    result = verdict(**changes)
    assert key in result.warnings and result.problems == ()


def test_a_trivial_single_edit_list_is_fine() -> None:
    assert verdict(edit_list_entries=1).warnings == ()


def test_a_silent_video_is_accepted() -> None:
    result = verdict(audio_codec=None, audio_khz=None, audio_channels=None)
    assert result.problems == () and result.warnings == ()


def test_a_mov_with_h264_and_aac_is_accepted() -> None:
    assert verdict(brand="qt", is_mov=True).problems == ()


def test_limits_are_a_parameter_not_a_global() -> None:
    short = dataclasses.replace(REELS_LIMITS, max_seconds=20)
    assert "publish.video_too_long" in check_video(facts(duration_s=30.0), short, MB).problems
    assert "publish.video_too_long" not in check_video(facts(duration_s=30.0), REELS_LIMITS, MB).problems
    mp4_only = dataclasses.replace(REELS_LIMITS, containers=("mp4",))
    assert "publish.video_container" in check_video(facts(is_mov=True), mp4_only, MB).problems


def test_every_key_has_both_languages_and_a_concrete_fix() -> None:
    result = verdict(
        moov_first=False, fragmented=True, video_codec="vp09", audio_codec="mp3", duration_s=2.0,
        fps=70.0, width=3000, audio_khz=96.0, audio_channels=6, edit_list_entries=3, bitrate_mbps=40.0,
    )  # fmt: skip
    keys = {
        *result.problems, *result.warnings, *result.not_checked,
        "publish.video_too_big", "publish.video_no_video_track", "publish.video_container",
        "publish.video_not_vertical", "publish.video_aspect",
    }  # fmt: skip
    for key in keys:
        entry = MESSAGES[key]
        assert entry["en"].strip() and entry["pt-BR"].strip() and entry["en"] != entry["pt-BR"], key


def test_a_built_file_flows_from_inspector_to_verdict() -> None:
    data = build_mp4(Spec(moov_first=False, audio=None))
    found = inspect_mp4(io.BytesIO(data), len(data))
    assert isinstance(found, VideoFacts)
    result = check_video(found, REELS_LIMITS, len(data))
    assert result.problems == ("publish.video_moov_last",)  # silent and vertical: nothing else

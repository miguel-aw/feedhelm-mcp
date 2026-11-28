"""Compare local video facts with the Reels limits table. Pure: facts and limits in, catalog keys out.

Problems block a publish; warnings never do; `not_checked` says what cannot be known without
decoding the video, so a pass is never presented as a guarantee. A silent video is accepted.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from feedhelm_mcp.publish.limits_table import VideoLimits
from feedhelm_mcp.publish.mp4 import VideoFacts

ASPECT_TOLERANCE: Final = 0.02
K_NOT_CHECKED: Final = "publish.video_not_checked_scan"


@dataclass(frozen=True)
class VideoVerdict:
    problems: tuple[str, ...]
    warnings: tuple[str, ...]
    not_checked: tuple[str, ...]


type Rule = Callable[[VideoFacts, VideoLimits, int], str | None]


def _structure(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if limits.moov_first and not facts.moov_first:
        return "publish.video_moov_last"
    if facts.fragmented:
        return "publish.video_fragmented"
    container = "mov" if facts.is_mov else "mp4"
    return None if container in limits.containers else "publish.video_container"


def _video_track(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if facts.video_codec is None:
        return "publish.video_no_video_track"
    return None if facts.video_codec in limits.video_codecs else "publish.video_codec"


def _audio_codec(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if facts.audio_codec is None:
        return None  # silent video is fine
    return None if facts.audio_codec in limits.audio_codecs else "publish.audio_codec"


def _length(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if facts.duration_s is None:
        return None
    if facts.duration_s < limits.min_seconds:
        return "publish.video_too_short"
    return "publish.video_too_long" if facts.duration_s > limits.max_seconds else None


def _size(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    return "publish.video_too_big" if size > limits.max_bytes else None


def _fps(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if facts.fps is None:
        return None
    return None if limits.min_fps <= facts.fps <= limits.max_fps else "publish.video_fps"


def _width(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    return "publish.video_too_wide" if facts.width and facts.width > limits.max_width else None


def _aspect(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if not (facts.width and facts.height):
        return None
    ratio = facts.width / facts.height
    return None if limits.aspect_min <= ratio <= limits.aspect_max else "publish.video_aspect"


def _audio_rate(facts: VideoFacts, limits: VideoLimits, size: int) -> str | None:
    if facts.audio_khz is not None and facts.audio_khz > limits.max_audio_khz:
        return "publish.audio_rate"
    if facts.audio_channels is not None and facts.audio_channels > limits.max_audio_channels:
        return "publish.audio_channels"
    return None


PROBLEM_RULES: Final[tuple[Rule, ...]] = (
    _structure, _video_track, _audio_codec, _length, _size, _fps, _width, _aspect, _audio_rate,
)  # fmt: skip


def _not_vertical(facts: VideoFacts, limits: VideoLimits) -> str | None:
    if not (facts.width and facts.height):
        return None
    wanted = limits.preferred_aspect[0] / limits.preferred_aspect[1]
    return (
        None if abs(facts.width / facts.height - wanted) <= ASPECT_TOLERANCE else "publish.video_not_vertical"
    )


def _warnings(facts: VideoFacts, limits: VideoLimits) -> tuple[str, ...]:
    found = [
        _not_vertical(facts, limits),
        "publish.video_high_bitrate"
        if facts.bitrate_mbps is not None and facts.bitrate_mbps > limits.max_video_mbps
        else None,
        "publish.video_edit_list" if facts.edit_list_entries > 1 else None,
    ]
    return tuple(key for key in found if key is not None)


def check_video(facts: VideoFacts, limits: VideoLimits, file_size: int) -> VideoVerdict:
    problems = tuple(key for rule in PROBLEM_RULES if (key := rule(facts, limits, file_size)) is not None)
    return VideoVerdict(problems=problems, warnings=_warnings(facts, limits), not_checked=(K_NOT_CHECKED,))

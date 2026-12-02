"""Meta's publishing limits as immutable data. No I/O, no text.

Every number here comes from Meta's content publishing reference and may change; they are kept in
one table (not scattered literals) so a doc update is a one-file change.
"""

from dataclasses import dataclass
from typing import Final

LIMITS_SOURCE_URL: Final = (
    "https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media"
)
LIMITS_CHECKED_ON: Final = "2026-12-02"

# Meta documents up to 20 carousel items, images and videos mixed, as of LIMITS_CHECKED_ON. Only 2 and 3
# items were tried live, so more than CAROUSEL_LIVE_TESTED_ITEMS is labelled unverified in the docs.
CAROUSEL_MIN_ITEMS: Final = 2
CAROUSEL_MAX_ITEMS: Final = 20
CAROUSEL_LIVE_TESTED_ITEMS: Final = 10

_MIB: Final = 1024**2


@dataclass(frozen=True)
class VideoLimits:
    containers: tuple[str, ...]
    video_codecs: tuple[str, ...]
    audio_codecs: tuple[str, ...]
    min_seconds: int
    max_seconds: int
    max_bytes: int
    min_fps: int
    max_fps: int
    max_width: int
    max_video_mbps: int
    max_audio_khz: int
    max_audio_channels: int
    aspect_min: float
    aspect_max: float
    preferred_aspect: tuple[int, int]
    moov_first: bool


@dataclass(frozen=True)
class ImageLimits:
    formats: tuple[str, ...]
    max_bytes: int
    aspect_min: float
    aspect_max: float
    min_width: int
    max_width: int


@dataclass(frozen=True)
class CaptionLimits:
    max_chars: int
    max_hashtags: int
    max_mentions: int


REELS_LIMITS: Final = VideoLimits(
    containers=("mp4", "mov"),
    video_codecs=("h264", "hevc"),
    audio_codecs=("aac",),
    min_seconds=3,
    max_seconds=900,
    max_bytes=300 * _MIB,
    min_fps=23,
    max_fps=60,
    max_width=1920,
    max_video_mbps=25,
    max_audio_khz=48,
    max_audio_channels=2,
    aspect_min=0.01,
    aspect_max=10.0,
    preferred_aspect=(9, 16),
    moov_first=True,
)

# Story videos (media reference, Story Video Specifications): up to 60 s and 100 MB, aspect 0.1 to 10.
STORY_VIDEO_LIMITS: Final = VideoLimits(
    containers=("mp4", "mov"),
    video_codecs=("h264", "hevc"),
    audio_codecs=("aac",),
    min_seconds=3,
    max_seconds=60,
    max_bytes=100 * _MIB,
    min_fps=23,
    max_fps=60,
    max_width=1920,
    max_video_mbps=25,
    max_audio_khz=48,
    max_audio_channels=2,
    aspect_min=0.1,
    aspect_max=10.0,
    preferred_aspect=(9, 16),
    moov_first=True,
)

IMAGE_LIMITS: Final = ImageLimits(
    formats=("jpeg",),
    max_bytes=8 * _MIB,
    aspect_min=0.8,
    aspect_max=1.91,
    min_width=320,
    max_width=1440,
)

CAPTION_LIMITS: Final = CaptionLimits(max_chars=2200, max_hashtags=30, max_mentions=20)

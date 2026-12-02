"""The checks every local carousel item goes through: a JPEG picture or an MP4 or MOV video.

Bucket first (nothing is read from disk when the bucket is missing), then each file on a worker thread.
Meta states no separate video limits for carousel items, so a video is checked against the Reels limits
(the strictest documented ones). No problem key, message or log line carries a path or a file name; a
refusal names the position only.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.limits_table import IMAGE_LIMITS, REELS_LIMITS
from feedhelm_mcp.publish.local_file import (
    ALLOWED_SUFFIXES,
    LocalProblem,
    LocalVideo,
    effective_allowed_dirs,
    intake_local_video,
)
from feedhelm_mcp.publish.local_image import LocalImage, intake_local_image
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.reel_intake import require_bucket
from feedhelm_mcp.tools.runtime import ReadRuntime


@dataclass(frozen=True)
class MediaFile:
    image: LocalImage | None = None
    video: LocalVideo | None = None


@dataclass(frozen=True)
class CarouselIntake:
    files: tuple[MediaFile, ...]
    config: BucketConfig


def _is_video(path: str) -> bool:
    return Path(path).suffix.lower() in ALLOWED_SUFFIXES


async def intake_carousel_files(
    rt: ReadRuntime, settings: Settings, ports: FilePorts, paths: Sequence[str]
) -> CarouselIntake:
    config = require_bucket(ports)
    allowed = effective_allowed_dirs(settings.local_media_dirs, ports.home())
    files: list[MediaFile] = []
    for position, path in enumerate(paths, start=1):
        if _is_video(path):
            found: LocalImage | LocalVideo | LocalProblem = await asyncio.to_thread(
                intake_local_video, path, allowed_dirs=allowed, limits=REELS_LIMITS
            )
        else:
            found = await asyncio.to_thread(
                intake_local_image, path, allowed_dirs=allowed, limits=IMAGE_LIMITS
            )
        if isinstance(found, LocalProblem):
            raise ToolProblem("publish.item_problem", position=position, reason=t(found.key, rt.lang))
        if isinstance(found, LocalVideo):
            if found.verdict.problems:
                reason = " ".join(t(key, rt.lang) for key in found.verdict.problems)
                raise ToolProblem("publish.item_problem", position=position, reason=reason)
            files.append(MediaFile(video=found))
        else:
            files.append(MediaFile(image=found))
    return CarouselIntake(tuple(files), config)

"""The checks every local Story file goes through: a JPEG picture or an MP4 or MOV video.

Bucket first (nothing is read from disk when the bucket is missing), then the file on a worker thread.
A video is checked against the Story limits (60 seconds, 100 MB). No problem key, message or log line
ever carries a path or a file name.
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.limits_table import IMAGE_LIMITS, STORY_VIDEO_LIMITS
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
class StoryIntake:
    config: BucketConfig
    image: LocalImage | None = None
    video: LocalVideo | None = None


async def intake_story_file(rt: ReadRuntime, settings: Settings, ports: FilePorts, path: str) -> StoryIntake:
    config = require_bucket(ports)
    allowed = effective_allowed_dirs(settings.local_media_dirs, ports.home())
    if Path(path).suffix.lower() in ALLOWED_SUFFIXES:
        video = await asyncio.to_thread(
            intake_local_video, path, allowed_dirs=allowed, limits=STORY_VIDEO_LIMITS
        )
        if isinstance(video, LocalProblem):
            raise ToolProblem(video.key)
        if video.verdict.problems:
            raise ToolProblem(
                "publish.video_problems", fixes=" ".join(t(key, rt.lang) for key in video.verdict.problems)
            )
        return StoryIntake(config, video=video)
    image = await asyncio.to_thread(intake_local_image, path, allowed_dirs=allowed, limits=IMAGE_LIMITS)
    if isinstance(image, LocalProblem):
        raise ToolProblem(image.key)
    return StoryIntake(config, image=image)

"""The checks every local picture goes through before publish_image_file / publish_carousel_file.

Bucket first (nothing is read from disk when the bucket is missing), then each file on a worker thread.
No problem key, message or log line carries a path or a file name; a carousel refusal names the
position only.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.limits_table import IMAGE_LIMITS
from feedhelm_mcp.publish.local_file import LocalProblem, effective_allowed_dirs
from feedhelm_mcp.publish.local_image import LocalImage, intake_local_image
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.reel_intake import require_bucket
from feedhelm_mcp.tools.runtime import ReadRuntime


@dataclass(frozen=True)
class ImageIntake:
    images: tuple[LocalImage, ...]
    config: BucketConfig


async def intake_image_files(
    rt: ReadRuntime, settings: Settings, ports: FilePorts, paths: Sequence[str]
) -> ImageIntake:
    config = require_bucket(ports)
    allowed = effective_allowed_dirs(settings.local_media_dirs, ports.home())
    images: list[LocalImage] = []
    for position, path in enumerate(paths, start=1):
        found = await asyncio.to_thread(intake_local_image, path, allowed_dirs=allowed, limits=IMAGE_LIMITS)
        if isinstance(found, LocalProblem):
            if len(paths) == 1:
                raise ToolProblem(found.key)
            raise ToolProblem("publish.item_problem", position=position, reason=t(found.key, rt.lang))
        images.append(found)
    return ImageIntake(tuple(images), config)

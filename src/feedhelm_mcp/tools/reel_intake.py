"""The checks every local-file Reel goes through, shared by publish_reel_file and schedule_reel.

Route and bucket checks first, then the file itself on a worker thread. The result holds the facts the
caller needs; no problem key, message or log line ever carries a path or a file name.
"""

import asyncio
from dataclasses import dataclass

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.limits_table import REELS_LIMITS
from feedhelm_mcp.publish.local_file import (
    LocalProblem,
    LocalVideo,
    effective_allowed_dirs,
    intake_local_video,
)
from feedhelm_mcp.publish.resumable import route_allowed
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime


@dataclass(frozen=True)
class ReelIntake:
    video: LocalVideo
    config: BucketConfig | None  # None on the direct-upload route (Route B)
    resumable: bool


def require_bucket(ports: FilePorts) -> BucketConfig:
    """The person's bucket configuration, or a plain refusal naming what is missing (names only)."""
    status, config = ports.load_bucket()
    if config is None:
        if status.status == "invalid_base_url":
            raise ToolProblem(status.key)
        raise ToolProblem("publish.bucket_not_configured")
    if not ports.extra_installed():
        raise ToolProblem("publish.s3_extra_missing")
    return config


async def intake_reel_file(
    rt: ReadRuntime, settings: Settings, ports: FilePorts, file_path: str
) -> ReelIntake:
    resumable = settings.reels_upload_route == "resumable"
    problem = route_allowed(settings) if resumable else None
    if problem is not None:
        raise ToolProblem(problem)
    config = None
    if not resumable:
        config = require_bucket(ports)
    allowed = effective_allowed_dirs(settings.local_media_dirs, ports.home())
    found = await asyncio.to_thread(intake_local_video, file_path, allowed_dirs=allowed, limits=REELS_LIMITS)
    if isinstance(found, LocalProblem):
        raise ToolProblem(found.key)
    if found.verdict.problems:
        fixes = " ".join(t(key, rt.lang) for key in found.verdict.problems)
        raise ToolProblem("publish.video_problems", fixes=fixes)
    return ReelIntake(found, config, resumable)

"""Intake of a local video file: allowed folders, regular file, size from stat, streamed hash, facts.

Synchronous on purpose (callers run it on a worker thread). The resolved path stays inside
`LocalVideo.resolved_path`, which is excluded from repr; no problem key, message or log line
ever carries a path or a file name.
"""

import hashlib
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from feedhelm_mcp.publish.limits_table import VideoLimits
from feedhelm_mcp.publish.mp4 import Mp4Problem, VideoFacts, inspect_mp4
from feedhelm_mcp.publish.mp4_boxes import ByteSource
from feedhelm_mcp.publish.video_check import VideoVerdict, check_video

CHUNK: Final = 1024 * 1024
ALLOWED_SUFFIXES: Final = (".mp4", ".mov")


@dataclass(frozen=True)
class LocalProblem:
    key: str


@dataclass(frozen=True)
class LocalVideo:
    facts: VideoFacts
    verdict: VideoVerdict
    sha256: str
    size: int
    ext: str
    is_mov: bool
    resolved_path: Path = field(repr=False)


def effective_allowed_dirs(configured: Sequence[Path], home: Path) -> list[Path]:
    """The configured folders, or the person's home folder when none are configured."""
    chosen = list(configured) if configured else [home]
    return [Path(os.path.expanduser(str(d))).resolve() for d in chosen]


def _inside(path: Path, allowed: Sequence[Path]) -> bool:
    return any(path.is_relative_to(folder.resolve()) for folder in allowed)


def _hash_stream(handle: ByteSource) -> str:
    digest = hashlib.sha256()
    while chunk := handle.read(CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


def hash_file(path: Path) -> str:
    """sha256 of a file, streamed in 1 MiB chunks."""
    with open(path, "rb") as handle:
        return _hash_stream(handle)


def open_regular_file(
    path_str: str, *, allowed_dirs: Sequence[Path]
) -> tuple[Path, os.stat_result] | LocalProblem:
    """Resolve a typed path (symlinks and ".." followed) and check it is a regular file in an allowed folder.

    The folder check runs first and on the resolved path: a symlink or ".." out of the allowed folders
    is refused, and a missing file outside them never reveals whether it exists.
    """
    try:
        resolved = Path(path_str).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return LocalProblem("publish.file_not_found")
    if not _inside(resolved, allowed_dirs):
        return LocalProblem("publish.file_outside_allowed")
    try:
        info = os.stat(resolved)
    except OSError:
        return LocalProblem("publish.file_not_found")
    if not stat.S_ISREG(info.st_mode):
        return LocalProblem("publish.file_not_regular")
    return resolved, info


def intake_local_video(
    path_str: str, *, allowed_dirs: Sequence[Path], limits: VideoLimits
) -> LocalVideo | LocalProblem:
    opened = open_regular_file(path_str, allowed_dirs=allowed_dirs)
    if isinstance(opened, LocalProblem):
        return opened
    resolved, info = opened
    suffix = resolved.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        return LocalProblem("publish.file_wrong_type")
    if info.st_size > limits.max_bytes:
        return LocalProblem("publish.video_too_big")
    try:
        with open(resolved, "rb") as handle:
            digest = _hash_stream(handle)
            facts = inspect_mp4(handle, info.st_size)
    except OSError:
        return LocalProblem("publish.file_not_found")
    if isinstance(facts, Mp4Problem):
        return LocalProblem(facts.key)
    return LocalVideo(
        facts=facts,
        verdict=check_video(facts, limits, info.st_size),
        sha256=digest,
        size=info.st_size,
        ext=suffix,
        is_mov=facts.is_mov,
        resolved_path=resolved,
    )

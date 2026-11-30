"""Intake of a local picture file for publish_image_file and publish_carousel_file.

Same folder rules as a local video (allowed folders, symlinks resolved, regular file). Instagram feed
pictures are JPEG only, so the check is on the file's first bytes, not just its name. Synchronous (run it
on a worker thread). No problem key, message or log line ever carries a path or a file name.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from feedhelm_mcp.publish.limits_table import ImageLimits
from feedhelm_mcp.publish.local_file import CHUNK, LocalProblem, open_regular_file

IMAGE_SUFFIXES: Final = (".jpg", ".jpeg")
JPEG_MAGIC: Final = b"\xff\xd8\xff"
IMAGE_EXT: Final = ".jpg"  # every uploaded object is stored under this extension
_KEY_MAP: Final = {
    "publish.file_not_found": "publish.image_not_found",
    "publish.file_not_regular": "publish.image_not_regular",
    "publish.file_outside_allowed": "publish.image_outside_allowed",
}


@dataclass(frozen=True)
class LocalImage:
    sha256: str
    size: int
    resolved_path: Path = field(repr=False)


def intake_local_image(
    path_str: str, *, allowed_dirs: Sequence[Path], limits: ImageLimits
) -> LocalImage | LocalProblem:
    opened = open_regular_file(path_str, allowed_dirs=allowed_dirs)
    if isinstance(opened, LocalProblem):
        return LocalProblem(_KEY_MAP.get(opened.key, opened.key))
    resolved, info = opened
    if resolved.suffix.lower() not in IMAGE_SUFFIXES:
        return LocalProblem("publish.image_not_jpeg")
    if info.st_size > limits.max_bytes:
        return LocalProblem("publish.image_too_big")
    digest = hashlib.sha256()
    try:
        with open(resolved, "rb") as handle:
            first = handle.read(CHUNK)
            if not first.startswith(JPEG_MAGIC):
                return LocalProblem("publish.image_not_jpeg")
            digest.update(first)
            while chunk := handle.read(CHUNK):
                digest.update(chunk)
    except OSError:
        return LocalProblem("publish.image_not_found")
    return LocalImage(sha256=digest.hexdigest(), size=info.st_size, resolved_path=resolved)

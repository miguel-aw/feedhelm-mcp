"""The per-job uploader of a local-file picture or carousel: re-hash, upload, HEAD the public URL.

The container's `image_url` is filled in only here, after the HEAD check succeeded for that file. A
carousel uploads every picture first; when one fails, the ones already uploaded are removed on a
best-effort basis (a leftover is still covered by the bucket's expiry rule). Object keys of a carousel
are stored on the job joined by a comma (keys are `prefix/<hex>.jpg`, so they never contain one).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.bucket import BucketConfig
from feedhelm_mcp.publish.builder import ContainerParams
from feedhelm_mcp.publish.deps import Uploader, UploadResult
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.file_upload import KEY_SEPARATOR, put_and_check, remove_quietly
from feedhelm_mcp.publish.jobs import JobRecord
from feedhelm_mcp.publish.local_image import IMAGE_EXT
from feedhelm_mcp.publish.object_store import IMAGE_CONTENT_TYPE, content_type_for
from feedhelm_mcp.redact.redactor import REDACTED


@dataclass(frozen=True)
class ImageSource:
    """One local file for a post: a JPEG picture, or (carousel children and Stories) an MP4 or MOV video."""

    path: Path
    sha256: str
    size: int
    video: bool = False
    ext: str = IMAGE_EXT
    is_mov: bool = False


def split_keys(object_key: str) -> list[str]:
    return [key for key in object_key.split(KEY_SEPARATOR) if key]


def make_image_uploader(
    *,
    ports: FilePorts,
    config: BucketConfig,
    settings: Settings,
    sources: Sequence[ImageSource],
    targets: Sequence[ContainerParams],
) -> Uploader:
    """One uploader for one picture (single source and its params) or for every carousel child."""

    async def upload(job: JobRecord) -> UploadResult:
        placed: list[str] = []
        try:
            for source, params in zip(sources, targets, strict=True):
                _, url = await put_and_check(
                    store=ports.store_factory(config),
                    ports=ports,
                    config=config,
                    settings=settings,
                    path=source.path,
                    sha256=source.sha256,
                    size=source.size,
                    ext=source.ext,
                    content_type=content_type_for(is_mov=source.is_mov)
                    if source.video
                    else IMAGE_CONTENT_TYPE,
                    content_prefix="video/" if source.video else "image/",
                    placed=placed,
                )
                params["video_url" if source.video else "image_url"] = url
        except Exception:
            if len(sources) > 1:
                await remove_quietly(ports, config, placed)
            raise
        joined = KEY_SEPARATOR.join(placed)
        masked = f"{REDACTED}/{placed[0]}" if len(placed) == 1 else f"{REDACTED}/{len(placed)} files"
        return UploadResult(object_key=joined, public_url_masked=masked)

    return upload

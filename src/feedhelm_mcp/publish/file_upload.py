"""The per-job uploader of a local-file Reel: re-hash, upload under a random key, HEAD the public URL.

The container's `video_url` is filled in only here, after the HEAD check succeeds, so a Reel is
never created from a URL nobody proved fetchable. The returned result carries the object key and
a masked URL; the real URL lives only in the in-memory container parameters.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.bucket import BucketConfig, public_url_for
from feedhelm_mcp.publish.builder import ContainerParams
from feedhelm_mcp.publish.deps import Uploader, UploadResult
from feedhelm_mcp.publish.executor import PublishFailedError
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.jobs import JobRecord
from feedhelm_mcp.publish.local_file import hash_file
from feedhelm_mcp.publish.local_image import IMAGE_EXT
from feedhelm_mcp.publish.object_store import (
    IMAGE_CONTENT_TYPE,
    ObjectStore,
    content_type_for,
    new_object_key,
)
from feedhelm_mcp.publish.public_head import head_check
from feedhelm_mcp.publish.resumable import ResumableUploader
from feedhelm_mcp.redact.redactor import REDACTED
from feedhelm_mcp.safety.problems import SafetyProblem

KEY_FILE_CHANGED = "publish.file_changed"
KEY_SEPARATOR = ","


@dataclass(frozen=True)
class CoverSource:
    """A Reel cover picture from a file: uploaded next to the video, its link goes in `cover_url`."""

    path: Path
    sha256: str
    size: int


async def remove_quietly(ports: FilePorts, config: BucketConfig, keys: Sequence[str]) -> None:
    """Best effort: a leftover object is still covered by the bucket's expiry rule."""
    for key in keys:
        try:
            await ports.store_factory(config).delete(key)
        except SafetyProblem:
            continue


def make_resumable_uploader(*, uploader: ResumableUploader, path: Path, sha256: str, size: int) -> Uploader:
    """Route B: re-hash the file, then send it to the job's container. No bucket, no public URL."""

    async def upload(job: JobRecord) -> UploadResult:
        if await asyncio.to_thread(hash_file, path) != sha256:
            raise PublishFailedError(KEY_FILE_CHANGED)
        if job.container_id is None:
            raise PublishFailedError("publish.resumable_upload_failed")
        await uploader.upload(job.container_id, path, size)
        return UploadResult(object_key="", public_url_masked="")

    return upload


async def put_and_check(
    *,
    store: ObjectStore,
    ports: FilePorts,
    config: BucketConfig,
    settings: Settings,
    path: Path,
    sha256: str,
    size: int,
    ext: str,
    content_type: str,
    content_prefix: str,
    placed: list[str] | None = None,
) -> tuple[str, str]:
    """Re-hash, upload under a random key, HEAD the public URL. Returns (object key, public URL).

    `placed` (when given) receives the key right after the upload, so a caller that uploads several
    files can remove the ones already there when a later step fails."""
    if await asyncio.to_thread(hash_file, path) != sha256:
        raise PublishFailedError(KEY_FILE_CHANGED)
    key = new_object_key(settings.media_key_prefix, ext)
    await store.put_file(path, key, content_type)
    if placed is not None:
        placed.append(key)
    url = public_url_for(config, key)
    verdict = await head_check(
        url,
        size,
        content_prefix=content_prefix,
        timeout=settings.public_head_timeout_seconds,
        transport=ports.head_transport,
    )
    if not verdict.ok:
        raise PublishFailedError(verdict.problem_key or "publish.public_url_unreachable")
    return key, url


def make_file_uploader(
    *,
    ports: FilePorts,
    config: BucketConfig,
    settings: Settings,
    path: Path,
    sha256: str,
    size: int,
    ext: str,
    is_mov: bool,
    params: ContainerParams,
    cover: CoverSource | None = None,
) -> Uploader:
    async def upload(job: JobRecord) -> UploadResult:
        key, url = await put_and_check(
            store=ports.store_factory(config),
            ports=ports,
            config=config,
            settings=settings,
            path=path,
            sha256=sha256,
            size=size,
            ext=ext,
            content_type=content_type_for(is_mov=is_mov),
            content_prefix="video/",
        )
        params["video_url"] = url
        keys = [key]
        if cover is not None:
            placed: list[str] = []
            try:
                cover_key, cover_url = await put_and_check(
                    store=ports.store_factory(config),
                    ports=ports,
                    config=config,
                    settings=settings,
                    path=cover.path,
                    sha256=cover.sha256,
                    size=cover.size,
                    ext=IMAGE_EXT,
                    content_type=IMAGE_CONTENT_TYPE,
                    content_prefix="image/",
                    placed=placed,
                )
            except Exception:
                await remove_quietly(ports, config, [key, *placed])  # no container exists yet
                raise
            params["cover_url"] = cover_url
            keys.append(cover_key)
        return UploadResult(object_key=KEY_SEPARATOR.join(keys), public_url_masked=f"{REDACTED}/{key}")

    return upload

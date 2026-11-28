"""Turn a stored schedule row back into the exact publish request, checked at run time.

Order of checks: the stored content must still hash to what the person approved, every public URL
must still be safe (DNS can change after scheduling; the server never fetches the URL itself), and
for videos the private spool copy must exist. The uploader re-hashes the spool file at upload time.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.publish.builder import reel_params, resumable_reel_params
from feedhelm_mcp.publish.file_ports import FilePorts
from feedhelm_mcp.publish.file_upload import make_file_uploader, make_resumable_uploader
from feedhelm_mcp.publish.resumable import ResumableUploader, route_allowed
from feedhelm_mcp.publish.urls import Resolver, check_public_url
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.scheduling.model import ScheduledItem
from feedhelm_mcp.scheduling.spool import SpoolError, spool_dir
from feedhelm_mcp.tools.publish_requests import (
    build_carousel_request,
    build_image_request,
    build_reel_file_request,
    build_reel_url_request,
)
from feedhelm_mcp.tools.publish_run import PublishRequest

KEY_CONTENT_CHANGED = "sched.content_changed"
KEY_URL_UNSAFE = "sched.url_now_unsafe"
KEY_SPOOL_MISSING = "sched.spool_missing"
KEY_NO_BUCKET = "publish.bucket_not_configured"
KEY_NO_EXTRA = "publish.s3_extra_missing"


@dataclass(frozen=True)
class ReplayContext:
    settings: Settings
    state_dir: Path
    resolver: Resolver
    file_ports: FilePorts
    resumable_uploader: Callable[[], ResumableUploader] | None


async def _urls_safe(request: PublishRequest, resolver: Resolver) -> bool:
    for url in request.urls:
        if not (await check_public_url(url, resolver)).ok:
            return False
    return True


def _spool_file(item: ScheduledItem, ctx: ReplayContext) -> Path | None:
    if item.spool_name is None:
        return None
    try:
        path = spool_dir(ctx.state_dir) / item.spool_name
    except OSError:
        return None
    if Path(item.spool_name).name != item.spool_name or path.is_symlink() or not path.is_file():
        return None
    return path


def _file_request(item: ScheduledItem, ctx: ReplayContext) -> PublishRequest | str:
    path = _spool_file(item, ctx)
    if path is None:
        return KEY_SPOOL_MISSING
    args = item.args
    sha256, size, ext = str(args["file_sha256"]), int(args["file_size"]), str(args["file_ext"])
    caption, ai, share = str(args["caption"]), bool(args["is_ai_generated"]), bool(args["share_to_feed"])
    if item.kind == "reel_resumable":
        problem = route_allowed(ctx.settings)
        if problem is not None:
            return problem
        if ctx.resumable_uploader is None:
            return "publish.resumable_off"
        return build_reel_file_request(
            args,
            kind="reel_resumable",
            params=resumable_reel_params(caption, ai=ai, share_to_feed=share),
            preview_fields={},
            uploader=make_resumable_uploader(
                uploader=ctx.resumable_uploader(), path=path, sha256=sha256, size=size
            ),
        )
    status, config = ctx.file_ports.load_bucket()
    if config is None:
        return status.key if status.status == "invalid_base_url" else KEY_NO_BUCKET
    if not ctx.file_ports.extra_installed():
        return KEY_NO_EXTRA
    params = reel_params("", caption, ai=ai, share_to_feed=share)
    return build_reel_file_request(
        args,
        kind="reel_file",
        params=params,
        preview_fields={},
        uploader=make_file_uploader(
            ports=ctx.file_ports,
            config=config,
            settings=ctx.settings,
            path=path,
            sha256=sha256,
            size=size,
            ext=ext,
            is_mov=ext == ".mov",
            params=params,
        ),
    )


async def replay_request(item: ScheduledItem, ctx: ReplayContext) -> PublishRequest | str:
    """The approved request again, or the catalog key saying why it cannot go out."""
    if canonical_hash(item.replay_tool, item.args) != item.payload_hash:
        return KEY_CONTENT_CHANGED
    try:
        if item.replay_tool == "publish_reel_file":
            return _file_request(item, ctx)
        request = {
            "publish_image": build_image_request,
            "publish_carousel": build_carousel_request,
            "publish_reel": build_reel_url_request,
        }[item.replay_tool](item.args)
    except (KeyError, TypeError, ValueError, SpoolError):
        return KEY_CONTENT_CHANGED
    if not await _urls_safe(request, ctx.resolver):
        return KEY_URL_UNSAFE
    return request

"""Pure builders for publish requests, shared by the publish tools and the scheduled runner.

Each builder takes the business args exactly as the tool hashes and audits them, and returns the
same `PublishRequest` the tool used to build inline. Publishing now and publishing later therefore
send the same content, the same AI flag and the same hash.
"""

from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import urlsplit

from feedhelm_mcp.publish.builder import (
    ContainerParams,
    child_params,
    image_params,
    reel_params,
    story_params,
)
from feedhelm_mcp.publish.deps import Uploader
from feedhelm_mcp.publish.executor import ContainerPlan
from feedhelm_mcp.publish.extras import PublishExtras, extras_from_args
from feedhelm_mcp.publish.flow import JobKind
from feedhelm_mcp.tools.publish_run import PublishRequest


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def build_image_request(args: Mapping[str, Any]) -> PublishRequest:
    url = str(args["image_url"])
    caption = str(args["caption"])
    ai = bool(args["is_ai_generated"])
    return PublishRequest(
        tool="publish_image",
        kind="image",
        args=dict(args),
        urls=(url,),
        caption=caption,
        plan=ContainerPlan(
            kind="image",
            params=image_params(
                url,
                caption,
                ai=ai,
                alt_text=args.get("alt_text"),
                extras=extras_from_args(args).container_params(),
            ),
            caption=caption,
            ai=ai,
        ),
        preview_fields={"url_host": _host(url), "is_ai_generated": ai},
    )


def build_carousel_request(args: Mapping[str, Any]) -> PublishRequest:
    items = [dict(item) for item in args["items"]]
    caption = str(args["caption"])
    ai = bool(args["is_ai_generated"])
    return PublishRequest(
        tool="publish_carousel",
        kind="carousel",
        args={**args, "items": items},
        urls=tuple(str(item["url"]) for item in items),
        caption=caption,
        plan=ContainerPlan(
            kind="carousel",
            children=tuple(
                child_params(str(item["url"]), item.get("kind", "image"), alt_text=item.get("alt_text"))
                for item in items
            ),
            caption=caption,
            ai=ai,
            parent_extras=extras_from_args(args).container_params(),
        ),
        expected_children=len(items),
        preview_fields={
            "item_count": len(items),
            "url_host": _host(str(items[0]["url"])),
            "is_ai_generated": ai,
        },
    )


def build_reel_url_request(args: Mapping[str, Any]) -> PublishRequest:
    url = str(args["video_url"])
    caption = str(args["caption"])
    ai = bool(args["is_ai_generated"])
    share = bool(args["share_to_feed"])
    return PublishRequest(
        tool="publish_reel",
        kind="reel_url",
        args=dict(args),
        urls=(url,),
        caption=caption,
        plan=ContainerPlan(
            kind="reel_url",
            params=reel_params(
                url,
                caption,
                ai=ai,
                share_to_feed=share,
                thumb_offset_ms=args.get("thumb_offset_ms"),
                extras=extras_from_args(args).container_params(),
            ),
            caption=caption,
            ai=ai,
        ),
        preview_fields={"url_host": _host(url), "is_ai_generated": ai, "share_to_feed": share},
    )


def build_story_url_request(args: Mapping[str, Any]) -> PublishRequest:
    url = str(args["media_url"])
    kind: Literal["image", "video"] = "video" if args["media_kind"] == "video" else "image"
    ai = bool(args["is_ai_generated"])
    return PublishRequest(
        tool="publish_story",
        kind="story_url",
        args=dict(args),
        urls=(url,),
        caption="",
        plan=ContainerPlan(
            kind="story_url",
            params=story_params(url, kind, ai=ai, extras=extras_from_args(args).container_params()),
            ai=ai,
        ),
        preview_fields={"url_host": _host(url), "media_kind": kind, "is_ai_generated": ai},
    )


def build_story_file_request(
    args: Mapping[str, Any],
    *,
    params: ContainerParams,
    preview_fields: Mapping[str, Any],
    uploader: Uploader,
) -> PublishRequest:
    """The local-file Story request. The args hold the file's hash, size and extension, never its path."""
    ai = bool(args["is_ai_generated"])
    return PublishRequest(
        tool="publish_story_file",
        kind="story_file",
        args=dict(args),
        urls=(),
        caption="",
        plan=ContainerPlan(kind="story_file", params=params, ai=ai),
        preview_fields={**preview_fields, "is_ai_generated": ai},
        uploader=uploader,
    )


def build_reel_file_request(
    args: Mapping[str, Any],
    *,
    kind: JobKind,
    params: ContainerParams,
    preview_fields: Mapping[str, Any],
    uploader: Uploader | None,
) -> PublishRequest:
    """The local-file Reel request. The args hold the file's hash, size and extension, never its path."""
    caption = str(args["caption"])
    ai = bool(args["is_ai_generated"])
    share = bool(args["share_to_feed"])
    return PublishRequest(
        tool="publish_reel_file",
        kind=kind,
        args=dict(args),
        urls=(),
        caption=caption,
        plan=ContainerPlan(kind=kind, params=params, caption=caption, ai=ai),
        preview_fields={**preview_fields, "is_ai_generated": ai, "share_to_feed": share},
        uploader=uploader,
    )


def build_image_file_request(
    args: Mapping[str, Any],
    *,
    params: ContainerParams,
    preview_fields: Mapping[str, Any],
    uploader: Uploader,
) -> PublishRequest:
    """The local-file picture request. The args hold the file's hash, size and extension, never its path."""
    caption = str(args["caption"])
    ai = bool(args["is_ai_generated"])
    return PublishRequest(
        tool="publish_image_file",
        kind="image_file",
        args=dict(args),
        urls=(),
        caption=caption,
        plan=ContainerPlan(kind="image_file", params=params, caption=caption, ai=ai),
        preview_fields={**preview_fields, "is_ai_generated": ai},
        uploader=uploader,
    )


def build_carousel_file_request(
    args: Mapping[str, Any],
    *,
    children: tuple[ContainerParams, ...],
    preview_fields: Mapping[str, Any],
    uploader: Uploader,
    extras: PublishExtras | None = None,
) -> PublishRequest:
    """The local-file carousel request. The args hold each file's hash and size, never a path."""
    caption = str(args["caption"])
    ai = bool(args["is_ai_generated"])
    return PublishRequest(
        tool="publish_carousel_file",
        kind="carousel_file",
        args={**args, "files": [dict(item) for item in args["files"]]},
        urls=(),
        caption=caption,
        plan=ContainerPlan(
            kind="carousel_file",
            children=children,
            caption=caption,
            ai=ai,
            parent_extras={} if extras is None else extras.container_params(),
        ),
        expected_children=len(children),
        preview_fields={**preview_fields, "item_count": len(children), "is_ai_generated": ai},
        uploader=uploader,
    )

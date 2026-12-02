"""Container parameters for every publish kind. Pure: no I/O.

This module is the ONLY owner of `is_ai_generated`: it is an explicit, keyword-required argument
(no default) set on single images, Reels and carousel parents, and never on carousel children.
"""

from typing import Final, Literal

from feedhelm_mcp.publish.limits_table import CAROUSEL_MAX_ITEMS, CAROUSEL_MIN_ITEMS

type ContainerParams = dict[str, str | int | bool]

ALT_TEXT_MAX_CHARS: Final = 1000
AI_FLAG: Final = "is_ai_generated"  # the field name, for read-back code that must not spell it itself


def _alt(alt_text: str | None) -> ContainerParams:
    if not alt_text:
        return {}
    if len(alt_text) > ALT_TEXT_MAX_CHARS:
        raise ValueError(f"alt_text is longer than {ALT_TEXT_MAX_CHARS} characters")
    return {"alt_text": alt_text}


def image_params(
    url: str,
    caption: str,
    *,
    ai: bool,
    alt_text: str | None = None,
    extras: ContainerParams | None = None,
) -> ContainerParams:
    return {"image_url": url, "caption": caption, "is_ai_generated": ai, **_alt(alt_text), **(extras or {})}


def story_params(
    url: str, kind: Literal["image", "video"], *, ai: bool, extras: ContainerParams | None = None
) -> ContainerParams:
    """A Story container: no caption (Meta's Story syntax has none), no alt text, no collaborators."""
    source: ContainerParams = {"image_url": url} if kind == "image" else {"video_url": url}
    return {"media_type": "STORIES", **source, "is_ai_generated": ai, **(extras or {})}


def child_params(
    url: str, kind: Literal["image", "video"], *, alt_text: str | None = None
) -> ContainerParams:
    """A carousel child: never a caption and never the AI flag (it belongs to the parent)."""
    if kind == "image":
        return {"is_carousel_item": True, "image_url": url, **_alt(alt_text)}
    return {"is_carousel_item": True, "media_type": "VIDEO", "video_url": url}


def carousel_params(
    child_ids: list[str], caption: str, *, ai: bool, extras: ContainerParams | None = None
) -> ContainerParams:
    if not CAROUSEL_MIN_ITEMS <= len(child_ids) <= CAROUSEL_MAX_ITEMS:
        raise ValueError(f"a carousel needs {CAROUSEL_MIN_ITEMS} to {CAROUSEL_MAX_ITEMS} items")
    return {
        "media_type": "CAROUSEL",
        "children": ",".join(child_ids),
        "caption": caption,
        "is_ai_generated": ai,
        **(extras or {}),
    }


def resumable_reel_params(
    caption: str, *, ai: bool, share_to_feed: bool, extras: ContainerParams | None = None
) -> ContainerParams:
    """Route B container: no video_url, the file is sent to the container afterwards."""
    return {
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": caption,
        "is_ai_generated": ai,
        "share_to_feed": share_to_feed,
        **(extras or {}),
    }


def reel_params(
    url: str,
    caption: str,
    *,
    ai: bool,
    share_to_feed: bool,
    thumb_offset_ms: int | None = None,
    extras: ContainerParams | None = None,
) -> ContainerParams:
    params: ContainerParams = {
        "media_type": "REELS",
        "video_url": url,
        "caption": caption,
        "is_ai_generated": ai,
        "share_to_feed": share_to_feed,
        **(extras or {}),
    }
    if thumb_offset_ms is not None:
        if thumb_offset_ms < 0:
            raise ValueError("thumb_offset must not be negative")
        params["thumb_offset"] = thumb_offset_ms
    return params

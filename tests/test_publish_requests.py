"""The shared publish request builders: the same business args give the same request and hash.

The expected hashes were captured from the inline construction the tools used before the refactor.
"""

from typing import Any

from feedhelm_mcp.publish.builder import image_params, reel_params, resumable_reel_params
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.tools.publish_requests import (
    build_carousel_request,
    build_image_request,
    build_reel_file_request,
    build_reel_url_request,
)

IMAGE_ARGS: dict[str, Any] = {
    "image_url": "https://cdn.example.com/a.jpg",
    "caption": "hi",
    "is_ai_generated": True,
    "alt_text": None,
}
CAROUSEL_ARGS: dict[str, Any] = {
    "items": [
        {"url": "https://cdn.example.com/a.jpg", "kind": "image", "alt_text": None},
        {"url": "https://cdn.example.com/b.mp4", "kind": "video", "alt_text": "x"},
    ],
    "caption": "c",
    "is_ai_generated": False,
}
REEL_ARGS: dict[str, Any] = {
    "video_url": "https://cdn.example.com/r.mp4",
    "caption": "c",
    "is_ai_generated": True,
    "share_to_feed": True,
    "thumb_offset_ms": None,
}
FILE_ARGS: dict[str, Any] = {
    "file_sha256": "a" * 64,
    "file_size": 10,
    "file_ext": ".mp4",
    "caption": "c",
    "is_ai_generated": True,
    "share_to_feed": True,
}

HASH_IMAGE = "a58e7a76282dccb05f63b6a448f043e591f9fee17059dc8cd6a28eb38c95141a"
HASH_CAROUSEL = "3bdc0ebbdf5df9cd64ee55727a591e189d2740b790b59be2e714626f5905a60d"
HASH_REEL = "9248e3b1a748f405e07347e85f1f931a5a46b543320798e6f8b81a7d4f1df3a5"
HASH_FILE = "b757b050856c6992c39a62fa5e7b88c097ef654fefa84394d7ee599e47a8eab7"
HASH_FILE_RESUMABLE = "a6ae56a16063a2831ae3a5b31c6effc6682dfd950dcd23a7ca1ac6dbab446059"


def test_image_request_hashes_like_the_old_tool() -> None:
    request = build_image_request(IMAGE_ARGS)
    assert request.tool == "publish_image"
    assert request.kind == "image"
    assert request.urls == ("https://cdn.example.com/a.jpg",)
    assert canonical_hash(request.tool, request.args) == HASH_IMAGE
    assert request.plan.params == image_params("https://cdn.example.com/a.jpg", "hi", ai=True, alt_text=None)
    assert request.preview_fields == {"url_host": "cdn.example.com", "is_ai_generated": True}


def test_carousel_request_hashes_like_the_old_tool() -> None:
    request = build_carousel_request(CAROUSEL_ARGS)
    assert request.kind == "carousel"
    assert request.expected_children == 2
    assert request.urls == ("https://cdn.example.com/a.jpg", "https://cdn.example.com/b.mp4")
    assert len(request.plan.children) == 2
    assert canonical_hash(request.tool, request.args) == HASH_CAROUSEL
    assert request.preview_fields["item_count"] == 2


def test_reel_url_request_hashes_like_the_old_tool() -> None:
    request = build_reel_url_request(REEL_ARGS)
    assert request.kind == "reel_url"
    assert canonical_hash(request.tool, request.args) == HASH_REEL
    assert request.plan.params == reel_params(
        "https://cdn.example.com/r.mp4", "c", ai=True, share_to_feed=True, thumb_offset_ms=None
    )
    assert request.preview_fields["share_to_feed"] is True


def test_reel_file_request_carries_hash_and_never_a_path() -> None:
    params = reel_params("", "c", ai=True, share_to_feed=True)
    request = build_reel_file_request(
        FILE_ARGS, kind="reel_file", params=params, preview_fields={"size": "1.0 MB"}, uploader=None
    )
    assert request.kind == "reel_file"
    assert request.urls == ()
    assert canonical_hash(request.tool, request.args) == HASH_FILE
    assert request.preview_fields == {"size": "1.0 MB", "is_ai_generated": True, "share_to_feed": True}
    assert "path" not in str(request.args)


def test_reel_file_resumable_request_keeps_the_route_key() -> None:
    args = {**FILE_ARGS, "route": "resumable"}
    params = resumable_reel_params("c", ai=True, share_to_feed=True)
    request = build_reel_file_request(
        args, kind="reel_resumable", params=params, preview_fields={}, uploader=None
    )
    assert request.kind == "reel_resumable"
    assert canonical_hash(request.tool, request.args) == HASH_FILE_RESUMABLE

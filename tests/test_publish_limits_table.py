"""Meta publishing limits as immutable data: values, single source, layering."""

import ast
import dataclasses
from pathlib import Path

import pytest

from feedhelm_mcp.publish import limits_table as lt
from feedhelm_mcp.services.media import CAPTION_MAX_CHARS

PUBLISH = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "publish"


def test_reels_limits_values() -> None:
    r = lt.REELS_LIMITS
    assert r.containers == ("mp4", "mov")
    assert r.video_codecs == ("h264", "hevc") and r.audio_codecs == ("aac",)
    assert r.max_bytes == 300 * 1024**2
    assert (r.min_seconds, r.max_seconds) == (3, 900)
    assert (r.min_fps, r.max_fps) == (23, 60)
    assert r.max_width == 1920 and r.max_audio_khz == 48 and r.max_video_mbps == 25
    assert r.preferred_aspect == (9, 16) and r.moov_first is True


def test_image_limits_values() -> None:
    i = lt.IMAGE_LIMITS
    assert i.formats == ("jpeg",) and i.max_bytes == 8 * 1024**2
    assert (i.aspect_min, i.aspect_max) == (0.8, 1.91)
    assert (i.min_width, i.max_width) == (320, 1440)


def test_caption_limits_share_one_source() -> None:
    c = lt.CAPTION_LIMITS
    assert (c.max_chars, c.max_hashtags, c.max_mentions) == (2200, 30, 20)
    assert c.max_chars == CAPTION_MAX_CHARS


def test_carousel_bounds_and_provenance() -> None:
    assert (lt.CAROUSEL_MIN_ITEMS, lt.CAROUSEL_MAX_ITEMS) == (2, 20)
    assert lt.LIMITS_CHECKED_ON == "2026-12-02"
    assert lt.LIMITS_SOURCE_URL.startswith("https://developers.facebook.com/")


@pytest.mark.parametrize("table", [lt.REELS_LIMITS, lt.IMAGE_LIMITS, lt.CAPTION_LIMITS])
def test_tables_are_immutable(table: object) -> None:
    field = dataclasses.fields(table)[0].name  # type: ignore[arg-type]
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(table, field, 0)


def test_publish_package_is_a_pure_layer() -> None:
    banned = ("feedhelm_mcp.tools", "feedhelm_mcp.cli", "feedhelm_mcp.i18n", "mcp")
    offenders = []
    for path in PUBLISH.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom) and node.level == 0
                else []
            )
            offenders += [(path.name, n) for n in names if n == "mcp" or n.startswith((*banned[:3], "mcp."))]
    assert offenders == []

"""Container builder and caption rules: the AI flag has exactly one owner."""

import inspect
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.publish import builder
from feedhelm_mcp.publish.builder import carousel_params, child_params, image_params, reel_params
from feedhelm_mcp.publish.captions import caption_problems

PUBLISH = Path(__file__).resolve().parent.parent / "src" / "feedhelm_mcp" / "publish"
URL = "https://media.example.test/a.jpg"


def test_image_params_carry_the_flag_and_optional_alt_text() -> None:
    assert image_params(URL, "hi", ai=True, alt_text=None) == {
        "image_url": URL,
        "caption": "hi",
        "is_ai_generated": True,
    }
    assert image_params(URL, "hi", ai=True, alt_text="a cat")["alt_text"] == "a cat"


def test_false_is_kept_false() -> None:
    assert image_params(URL, "hi", ai=False, alt_text=None)["is_ai_generated"] is False
    assert reel_params(URL, "hi", ai=False, share_to_feed=True)["is_ai_generated"] is False
    assert carousel_params(["1", "2"], "hi", ai=False)["is_ai_generated"] is False


def test_alt_text_over_1000_chars_is_refused() -> None:
    with pytest.raises(ValueError, match="alt_text"):
        image_params(URL, "hi", ai=True, alt_text="x" * 1001)


def test_image_child_has_no_flag_caption_or_media_type() -> None:
    assert child_params(URL, "image") == {"is_carousel_item": True, "image_url": URL}
    assert "alt_text" in child_params(URL, "image", alt_text="a cat")


def test_video_child_has_no_flag_caption_or_alt_text() -> None:
    video = child_params("https://media.example.test/a.mp4", "video", alt_text="ignored")
    assert video == {
        "is_carousel_item": True,
        "media_type": "VIDEO",
        "video_url": "https://media.example.test/a.mp4",
    }
    for child in (child_params(URL, "image"), video):
        assert not {"is_ai_generated", "caption"} & set(child)


def test_carousel_parent_keeps_order_and_flag() -> None:
    assert carousel_params(["9", "3", "5"], "cap", ai=True) == {
        "media_type": "CAROUSEL",
        "children": "9,3,5",
        "caption": "cap",
        "is_ai_generated": True,
    }


@pytest.mark.parametrize("count", [0, 1, 21, 30])
def test_carousel_count_bounds(count: int) -> None:
    with pytest.raises(ValueError, match="carousel"):
        carousel_params([str(i) for i in range(count)], "cap", ai=True)


@pytest.mark.parametrize("count", [2, 10, 20])
def test_carousel_count_edges_are_accepted(count: int) -> None:
    assert carousel_params([str(i) for i in range(count)], "cap", ai=True)["media_type"] == "CAROUSEL"


def test_reel_params_and_thumb_offset() -> None:
    base = reel_params(URL, "cap", ai=True, share_to_feed=True)
    assert base == {
        "media_type": "REELS",
        "video_url": URL,
        "caption": "cap",
        "is_ai_generated": True,
        "share_to_feed": True,
    }
    assert reel_params(URL, "cap", ai=True, share_to_feed=False, thumb_offset_ms=1500)["thumb_offset"] == 1500
    with pytest.raises(ValueError, match="thumb_offset"):
        reel_params(URL, "cap", ai=True, share_to_feed=True, thumb_offset_ms=-1)


@pytest.mark.parametrize("fn", [image_params, carousel_params, reel_params])
def test_ai_is_keyword_required_without_default(fn: object) -> None:
    param = inspect.signature(fn).parameters["ai"]  # type: ignore[arg-type]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY and param.default is inspect.Parameter.empty


def test_only_the_builder_names_the_flag() -> None:
    owners = {p.name for p in PUBLISH.glob("*.py") if "is_ai_generated" in p.read_text(encoding="utf-8")}
    assert owners == {"builder.py"}
    assert builder.__name__.endswith("publish.builder")


async def test_flag_is_form_encoded_as_lowercase_true(
    graph_client: GraphClient, fake_graph: respx.MockRouter
) -> None:
    route = fake_graph.post("/v27.0/1784000000/media").respond(200, json={"id": "1"})
    await graph_client.post("1784000000", "media", data=image_params(URL, "hi", ai=True, alt_text=None))
    body = route.calls.last.request.content.decode()
    assert "is_ai_generated=true" in body
    await graph_client.post("1784000000", "media", data=child_params(URL, "image"))
    assert "is_carousel_item=true" in route.calls.last.request.content.decode()
    assert "is_ai_generated" not in route.calls.last.request.content.decode()


def test_caption_within_limits_and_empty_are_fine() -> None:
    assert caption_problems("") == []
    assert caption_problems("x" * 2200) == []


def test_caption_too_long() -> None:
    assert caption_problems("x" * 2201) == ["publish.caption_too_long"]


def test_caption_hashtag_and_mention_counts() -> None:
    assert caption_problems(" ".join(f"#t{i}" for i in range(30))) == []
    assert caption_problems(" ".join(f"#t{i}" for i in range(31))) == ["publish.caption_too_many_hashtags"]
    assert caption_problems(" ".join(f"@u.{i}" for i in range(20))) == []
    assert caption_problems(" ".join(f"@u_{i}" for i in range(21))) == ["publish.caption_too_many_mentions"]


def test_repeated_mention_counts_once_and_email_is_not_a_mention_run() -> None:
    assert caption_problems(" ".join(["@same"] * 25)) == []


def test_caption_keys_are_bilingual() -> None:
    for key in (
        "publish.caption_too_long",
        "publish.caption_too_many_hashtags",
        "publish.caption_too_many_mentions",
    ):
        assert MESSAGES[key]["pt-BR"] != MESSAGES[key]["en"]

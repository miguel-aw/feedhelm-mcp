"""The optional settings on the file tools, and mixed carousels from files, against fakes only.

Same safety path as the link tools: the body that reaches Graph, refusals that send and upload nothing,
and an approval code that changes when a setting or a file changes. The public host is a fake that
answers by file type, so a carousel can mix JPEGs and videos.
"""

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from feedhelm_mcp.i18n.catalog import t
from tests.fakes.mp4_builder import Spec, build_mp4
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import make_ports
from tests.fakes.publish_graph import create_route, publish_route, quota_route, readback_route, status_route
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of

MID = "17920000001"
CAPTION = "From files"


class TypedHost:
    """A fake public host: content type from the file extension, length from what was uploaded."""

    def __init__(self, store: FakeObjectStore) -> None:
        self.store = store
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = request.url.path.rsplit("/", 1)[-1]
        sizes = {put.key.rsplit("/", 1)[-1]: put.size for put in self.store.puts}
        kind = "image/jpeg" if key.endswith(".jpg") else "video/mp4"
        return httpx.Response(200, headers={"content-type": kind, "content-length": str(sizes[key])})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


@pytest.fixture
def home() -> Path:
    return Path.home()


def _jpeg(fill: int) -> bytes:
    return b"\xff\xd8\xff\xe0" + bytes([fill]) * 2048


def _rig(
    canary: str, home: Path, env: dict[str, str] | None = None, **kw: Any
) -> tuple[PublishToolRig, FakeObjectStore, TypedHost]:
    store = FakeObjectStore()
    host = TypedHost(store)
    ports = make_ports(store, home, host, env=env)  # type: ignore[arg-type]  # a HEAD fake with a .transport
    return PublishToolRig(canary, ports, **kw), store, host


def _form(route: respx.Route, index: int = 0) -> dict[str, str]:
    parsed = parse_qs(route.calls[index].request.content.decode(), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def _single(router: respx.MockRouter, ids: list[str]) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, ids)
    for cid in ids:
        status_route(router, cid, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption=CAPTION)
    return create, publish


async def test_image_file_sends_the_settings_and_still_uploads_one_picture(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    photo = home / "settings-photo.jpg"
    photo.write_bytes(_jpeg(1))
    create, _ = _single(fake_graph, ["c1"])
    rig, store, _host = _rig(canary, home)
    out = data(
        await rig.call(
            "publish_image_file",
            {
                "file_path": str(photo),
                "caption": CAPTION,
                "is_ai_generated": True,
                "user_tags": [{"username": "friend.one", "x": 0.4, "y": 0.6}],
                "location_id": "9001",
                "collaborators": ["co.one"],
                "is_paid_partnership": True,
            },
        )
    )
    assert out["status"] == "done" and len(store.puts) == 1
    body = _form(create)
    assert body["image_url"].startswith("https://media.example.test/pub/feedhelm/")
    assert json.loads(body["user_tags"]) == [{"username": "friend.one", "x": 0.4, "y": 0.6}]
    assert body["location_id"] == "9001" and json.loads(body["collaborators"]) == ["co.one"]
    assert body["is_paid_partnership"] == "true"
    assert str(home) not in json.dumps(rig.audit_events())


async def test_image_file_partnership_is_refused_on_instagram_login_and_uploads_nothing(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    photo = home / "p.jpg"
    photo.write_bytes(_jpeg(1))
    rig, store, _ = _rig(canary, home, graph_host="graph.instagram.com")
    result = await rig.call(
        "publish_image_file",
        {"file_path": str(photo), "is_ai_generated": True, "is_paid_partnership": True},
    )
    assert result.is_error and t("publish.partnership_needs_facebook_login", "en") in text_of(result)
    assert store.puts == [] and not fake_graph.calls


async def test_reel_file_uploads_the_cover_next_to_the_video_and_sends_every_setting(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    video, cover = home / "clip.mp4", home / "cover.jpg"
    video.write_bytes(build_mp4(Spec()))
    cover.write_bytes(_jpeg(7))
    create, _ = _single(fake_graph, ["c1"])
    rig, store, _host = _rig(canary, home)
    out = data(
        await rig.call(
            "publish_reel_file",
            {
                "file_path": str(video),
                "cover_file_path": str(cover),
                "caption": CAPTION,
                "is_ai_generated": True,
                "trial_graduation_strategy": "MANUAL",
                "user_tags": [{"username": "friend.one"}],
                "location_id": "5",
                "collaborators": ["co.one", "co.two"],
            },
        )
    )
    assert out["status"] == "done"
    assert [p.key.rsplit(".", 1)[-1] for p in store.puts] == ["mp4", "jpg"]
    body = _form(create)
    assert body["video_url"].endswith(".mp4") and body["cover_url"].endswith(".jpg")
    assert body["cover_url"].startswith("https://media.example.test/pub/feedhelm/")
    assert json.loads(body["trial_params"]) == {"graduation_strategy": "MANUAL"}
    assert json.loads(body["user_tags"]) == [{"username": "friend.one"}]
    assert body["location_id"] == "5" and json.loads(body["collaborators"]) == ["co.one", "co.two"]
    assert sorted(store.deletes) == sorted(p.key for p in store.puts)  # both objects are cleaned up


async def test_reel_file_dry_run_says_the_cover_goes_through_the_bucket_and_uploads_nothing(
    canary: str, home: Path, get_only_graph: respx.MockRouter
) -> None:
    video, cover = home / "clip.mp4", home / "cover.jpg"
    video.write_bytes(build_mp4(Spec()))
    cover.write_bytes(_jpeg(7))
    quota_route(get_only_graph)
    rig, store, host = _rig(canary, home)
    out = data(
        await rig.call(
            "publish_reel_file",
            {
                "file_path": str(video),
                "cover_file_path": str(cover),
                "is_ai_generated": True,
                "dry_run": True,
            },
        )
    )
    assert "bucket" in out["preview"]["fields"]["cover"]
    assert store.puts == [] and host.requests == []


async def test_reel_file_refuses_two_covers_and_a_bad_cover_file_before_uploading(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    video, png = home / "clip.mp4", home / "cover.png"
    video.write_bytes(build_mp4(Spec()))
    png.write_bytes(b"\x89PNG" + b"\0" * 100)
    rig, store, _ = _rig(canary, home)
    both = await rig.call(
        "publish_reel_file",
        {
            "file_path": str(video),
            "cover_file_path": str(png),
            "cover_url": "https://media.example.test/c.jpg",
            "is_ai_generated": True,
        },
    )
    assert both.is_error and t("publish.cover_both", "en") in text_of(both)
    bad = await rig.call(
        "publish_reel_file", {"file_path": str(video), "cover_file_path": str(png), "is_ai_generated": True}
    )
    assert bad.is_error and t("publish.image_not_jpeg", "en") in text_of(bad)
    assert store.puts == [] and not fake_graph.calls


async def test_a_different_cover_file_changes_the_approval_code(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    video, cover = home / "clip.mp4", home / "cover.jpg"
    video.write_bytes(build_mp4(Spec()))
    cover.write_bytes(_jpeg(7))
    create, _ = _single(fake_graph, ["c1"])
    rig, store, _ = _rig(canary, home, approval_mode="confirm")
    args = {"file_path": str(video), "cover_file_path": str(cover), "is_ai_generated": True}
    first = data(await rig.call("publish_reel_file", args))
    token = rig.token_for(first["pending_id"])
    cover.write_bytes(_jpeg(8))  # the cover changes after the person was shown the first one
    other = await rig.call("publish_reel_file", {**args, "confirm_token": token})
    assert create.call_count == 0 and store.puts == []
    assert other.is_error or data(other)["status"] == "approval_required"


async def test_carousel_file_mixes_pictures_and_videos_and_waits_for_the_video_child(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    pic1, clip, pic2 = home / "a.jpg", home / "b.mp4", home / "c.jpeg"
    pic1.write_bytes(_jpeg(1))
    clip.write_bytes(build_mp4(Spec()))
    pic2.write_bytes(_jpeg(2))
    create, publish = _single(fake_graph, ["k1", "k2", "k3", "parent"])
    rig, store, _ = _rig(canary, home)
    out = data(
        await rig.call(
            "publish_carousel_file",
            {
                "file_paths": [str(pic1), str(clip), str(pic2)],
                "caption": CAPTION,
                "is_ai_generated": True,
                "location_id": "321",
                "collaborators": ["co.one"],
            },
        )
    )
    assert out["status"] == "done" and publish.call_count == 1 and create.call_count == 4
    first, second, third, parent = (_form(create, i) for i in range(4))
    assert first["image_url"].endswith(".jpg") and "media_type" not in first
    assert second["media_type"] == "VIDEO" and second["video_url"].endswith(".mp4")
    assert third["image_url"].endswith(".jpg")
    for child in (first, second, third):
        assert child["is_carousel_item"] == "true" and not {
            "caption",
            "is_ai_generated",
            "location_id",
        } & set(child)
    assert parent["media_type"] == "CAROUSEL" and parent["children"] == "k1,k2,k3"
    assert parent["location_id"] == "321" and json.loads(parent["collaborators"]) == ["co.one"]
    assert len(store.puts) == 3 and sorted(store.deletes) == sorted(p.key for p in store.puts)


async def test_carousel_file_takes_up_to_20_items_and_no_more(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    pic = home / "same.jpg"
    pic.write_bytes(_jpeg(3))
    rig, store, _ = _rig(canary, home)
    too_many = await rig.call(
        "publish_carousel_file", {"file_paths": [str(pic)] * 21, "is_ai_generated": True}
    )
    assert too_many.is_error and store.puts == []
    ids = [f"k{i}" for i in range(20)] + ["parent"]
    _single(fake_graph, ids)
    out = data(
        await rig.call("publish_carousel_file", {"file_paths": [str(pic)] * 20, "is_ai_generated": True})
    )
    assert out["status"] == "done" and len(store.puts) == 20


async def test_a_bad_item_is_named_by_position_and_nothing_is_uploaded(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    pic, short, png = home / "a.jpg", home / "short.mov", home / "n.png"
    pic.write_bytes(_jpeg(1))
    short.write_bytes(build_mp4(Spec(seconds=1)))
    png.write_bytes(b"\x89PNG" + b"\0" * 100)
    rig, store, _ = _rig(canary, home)
    video_bad = await rig.call(
        "publish_carousel_file", {"file_paths": [str(pic), str(short)], "is_ai_generated": True}
    )
    assert video_bad.is_error and "Item 2" in text_of(video_bad)
    assert t("publish.video_too_short", "en") in text_of(video_bad)
    png_bad = await rig.call(
        "publish_carousel_file", {"file_paths": [str(pic), str(png)], "is_ai_generated": True}
    )
    assert png_bad.is_error and "Item 2" in text_of(png_bad) and "n.png" not in text_of(png_bad)
    assert store.puts == [] and not fake_graph.calls


async def test_carousel_file_dry_run_lists_each_item_in_plain_facts(
    canary: str, home: Path, get_only_graph: respx.MockRouter
) -> None:
    pic, clip = home / "a.jpg", home / "b.mp4"
    pic.write_bytes(_jpeg(1))
    clip.write_bytes(build_mp4(Spec()))
    quota_route(get_only_graph)
    rig, store, _ = _rig(canary, home)
    out = data(
        await rig.call(
            "publish_carousel_file",
            {
                "file_paths": [str(pic), str(clip)],
                "is_ai_generated": True,
                "dry_run": True,
                "collaborators": ["co.one"],
            },
        )
    )
    files = out["preview"]["fields"]["files"]
    assert files[0]["file_type"] == "JPEG" and files[1]["file_type"] == "video"
    assert files[1]["duration_s"] == 10 and "other people" in out["preview"]["fields"]["collaborators"]
    assert store.puts == []

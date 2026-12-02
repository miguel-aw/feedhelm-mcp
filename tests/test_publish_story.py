"""publish_story and publish_story_file: Stories through the real MCP protocol and the unchanged guard.

Fakes only. What a Story cannot be read back for is asserted as plainly as what it can.
"""

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.permissions import preview_warning, required_permission
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE
from tests.fakes.graph_fixtures import error_body
from tests.fakes.mp4_builder import Spec, build_mp4
from tests.fakes.publish_graph import (
    IG,
    VERSION,
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of
from tests.test_publish_extras_files import _jpeg, _rig

CID, MID = "17910000001", "17920000001"
URL = "https://media.example.test/story.jpg"
VIDEO_URL = "https://media.example.test/story.mp4"
ARGS = {"media_url": URL, "is_ai_generated": True}


def _form(route: respx.Route, index: int = 0) -> dict[str, str]:
    parsed = parse_qs(route.calls[index].request.content.decode(), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def _happy(
    router: respx.MockRouter, product: str | None = "STORY"
) -> tuple[respx.Route, respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    read = readback_route(router, MID, media_product_type=product, caption=None, is_ai_generated=None)
    return create, publish, read


@pytest.fixture
def home() -> Path:
    return Path.home()


# -- listing and labels -----------------------------------------------------------------------------


async def test_story_tools_are_hidden_without_the_capability_and_labelled_experimental(canary: str) -> None:
    off = PublishToolRig(canary, write_capabilities=[])
    assert not {"publish_story"} & {tool.name for tool in await off.tools()}
    tool = next(t_ for t_ in await PublishToolRig(canary).tools() if t_.name == "publish_story")
    assert EXPERIMENTAL_TITLE in (tool.title or "") and EXPERIMENTAL in (tool.description or "")
    assert tool.annotations is not None and tool.annotations.read_only_hint is False
    schema = tool.input_schema
    assert {"media_url", "is_ai_generated"} <= set(schema["required"])
    assert "default" not in schema["properties"]["is_ai_generated"]
    assert set(schema["properties"]) >= {"media_kind", "user_tags"}
    for absent in ("caption", "alt_text", "collaborators", "location_id", "is_paid_partnership"):
        assert absent not in schema["properties"]


def test_the_permission_map_covers_both_story_tools() -> None:
    for tool in ("publish_story", "publish_story_file"):
        assert required_permission(tool, "graph.facebook.com") == "instagram_content_publish"
        assert required_permission(tool, "graph.instagram.com") == "instagram_business_content_publish"
        held = frozenset({"instagram_basic"})
        assert preview_warning(tool, "graph.facebook.com", held) == (
            "perm.warn_missing",
            {"permission": "instagram_content_publish"},
        )
        assert preview_warning(tool, "graph.facebook.com", None) == ("perm.warn_unknown", {})


# -- a Story from a link ----------------------------------------------------------------------------


async def test_an_image_story_is_published_once_and_says_what_could_not_be_read_back(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish, read = _happy(fake_graph)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_story", ARGS))
    assert out["status"] == "done" and out["media_id"] == MID
    assert create.call_count == 1 and publish.call_count == 1
    assert _form(create) == {"media_type": "STORIES", "image_url": URL, "is_ai_generated": "true"}
    asked = read.calls[0].request.url.params["fields"].split(",")
    assert "caption" not in asked and "is_ai_generated" not in asked and "media_product_type" in asked
    assert out["ai_label"] == "not_returned" and out["caption_attached"] == "not_checkable"
    assert out["product_check"] == "yes"
    assert t("publish.story_not_read_back", "en") in out["warnings"]
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]


async def test_a_video_story_uses_video_url_and_waits_for_the_container(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("IN_PROGRESS", None), ("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, media_product_type="STORY")
    out = data(
        await PublishToolRig(canary).call(
            "publish_story", {"media_url": VIDEO_URL, "media_kind": "video", "is_ai_generated": False}
        )
    )
    assert out["status"] == "done"
    assert _form(create) == {"media_type": "STORIES", "video_url": VIDEO_URL, "is_ai_generated": "false"}


async def test_story_people_tags_with_and_without_a_position(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, _, _ = _happy(fake_graph)
    tags = [{"username": "friend.one", "x": 0.3, "y": 0.7}, {"username": "friend_two"}]
    out = data(await PublishToolRig(canary).call("publish_story", {**ARGS, "user_tags": tags}))
    assert out["status"] == "done"
    assert json.loads(_form(create)["user_tags"]) == [
        {"username": "friend.one", "x": 0.3, "y": 0.7},
        {"username": "friend_two"},
    ]


async def test_story_refusals_send_nothing(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = PublishToolRig(canary)
    half = await rig.call("publish_story", {**ARGS, "user_tags": [{"username": "a", "x": 0.5}]})
    assert half.is_error and t("publish.extra_tag_position_pair", "en") in text_of(half)
    for hostile in ("@a", "a b", "<script>", 'a","x":1'):
        assert (await rig.call("publish_story", {**ARGS, "user_tags": [{"username": hostile}]})).is_error
    private = await rig.call("publish_story", {**ARGS, "media_url": "https://intranet.example.test/s.jpg"})
    assert private.is_error and t("publish.url_private_address", "en") in text_of(private)
    http = await rig.call("publish_story", {**ARGS, "media_url": "http://media.example.test/s.jpg"})
    assert http.is_error
    for extra in ({"collaborators": ["a"]}, {"location_id": "1"}, {"caption": "x"}, {"media_kind": "gif"}):
        assert (await rig.call("publish_story", {**ARGS, **extra})).is_error
    assert not fake_graph.calls


async def test_the_dry_run_changes_nothing_and_says_the_story_facts(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph, usage=2, total=50)
    rig = PublishToolRig(canary)
    out = data(
        await rig.call("publish_story", {**ARGS, "dry_run": True, "user_tags": [{"username": "friend.one"}]})
    )
    fields = out["preview"]["fields"]
    assert (
        out["status"] == "dry_run" and fields["media_kind"] == "image" and fields["is_ai_generated"] is True
    )
    assert "24 hours" in fields["story_note"] and "unverified" in fields["story_note"]
    assert "friend.one" in fields["people_tagged"] and fields["quota_used"] == 2
    assert [e["event"] for e in rig.audit_events()] == ["dry_run"]


async def test_the_dry_run_speaks_portuguese(canary: str, get_only_graph: respx.MockRouter) -> None:
    quota_route(get_only_graph)
    out = data(await PublishToolRig(canary, lang="pt-BR").call("publish_story", {**ARGS, "dry_run": True}))
    assert "24 horas" in out["preview"]["fields"]["story_note"]


async def test_approval_and_repeat_cover_the_media_and_the_tags(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, _, _ = _happy(fake_graph)
    rig = PublishToolRig(canary, approval_mode="confirm")
    pending = data(await rig.call("publish_story", ARGS))
    assert pending["status"] == "approval_required"
    token = rig.token_for(pending["pending_id"])
    swapped = await rig.call(
        "publish_story", {**ARGS, "media_url": "https://media.example.test/other.jpg", "confirm_token": token}
    )
    assert create.call_count == 0 and (swapped.is_error or data(swapped)["status"] == "approval_required")
    done = data(await rig.call("publish_story", {**ARGS, "confirm_token": token}))
    assert done["status"] == "done" and create.call_count == 1
    again = data(await rig.call("publish_story", ARGS))
    assert again["status"] == "duplicate" and again["job_id"] == done["job_id"] and create.call_count == 1


async def test_a_story_that_does_not_read_back_as_a_story_is_a_warning(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _happy(fake_graph, product="FEED")
    out = data(await PublishToolRig(canary).call("publish_story", ARGS))
    assert out["status"] == "done" and out["product_check"] == "no"
    assert t("publish.story_product_mismatch", "en") in out["warnings"]


async def test_a_failed_read_back_never_turns_a_live_story_into_an_error(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    fake_graph.get(f"/{VERSION}/{MID}").respond(400, json=error_body(100, None))
    out = data(await PublishToolRig(canary).call("publish_story", ARGS))
    assert out["status"] == "done" and out["media_id"] == MID
    assert t("publish.readback_failed", "en") in out["warnings"]
    assert t("publish.story_not_read_back", "en") in out["warnings"]


async def test_instagram_login_story_read_back_skips_the_product_field(
    tmp_path: Path, canary: str, fake_graph: respx.MockRouter
) -> None:
    from feedhelm_mcp.publish.readback import read_back_story
    from tests.fakes.publish_rig import publish_rig

    route = readback_route(fake_graph, MID, media_product_type="STORY")
    async with publish_rig(tmp_path, canary) as rig:
        verdict = await read_back_story(rig.reader, MID, "graph.instagram.com", account_key=IG)
    assert verdict.product_check == "not_checkable" and verdict.ai_label == "not_returned"
    assert verdict.warnings == ("publish.story_not_read_back",)
    assert route.calls[0].request.url.params["fields"] == "id,permalink,timestamp"


async def test_a_meta_refusal_is_plain_text_never_a_stack_trace(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    fake_graph.post(f"/{VERSION}/{IG}/media").mock(
        return_value=httpx.Response(400, json=error_body(100, None, message="Invalid parameter"))
    )
    result = await PublishToolRig(canary).call("publish_story", ARGS)
    assert result.is_error and t("fix.invalid_request", "en") in text_of(result)
    assert "Traceback" not in text_of(result) and "Invalid parameter" not in text_of(result)
    tagged = await PublishToolRig(canary).call(
        "publish_story",
        {**ARGS, "user_tags": [{"username": "friend.one"}], "idempotency_key": "other-key-0001"},
    )
    assert t("fix.publish_extras_rejected", "en") in text_of(tagged)


# -- a Story from a file ----------------------------------------------------------------------------


def _file_rig(canary: str, home: Path, **kw: Any) -> Any:
    return _rig(canary, home, **kw)


async def test_the_story_file_tool_is_verified_live_so_it_is_not_labelled_experimental(
    canary: str, home: Path
) -> None:
    tools = {t_.name: t_ for t_ in await _file_rig(canary, home)[0].tools()}
    tool = tools["publish_story_file"]
    assert EXPERIMENTAL_TITLE not in (tool.title or "") and EXPERIMENTAL not in (tool.description or "")


async def test_an_image_story_from_a_file_goes_through_the_bucket(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    photo = home / "story-photo.jpg"
    photo.write_bytes(_jpeg(4))
    create, publish, _ = _happy(fake_graph)
    rig, store, _host = _file_rig(canary, home)
    out = data(await rig.call("publish_story_file", {"file_path": str(photo), "is_ai_generated": True}))
    assert out["status"] == "done" and publish.call_count == 1
    body = _form(create)
    assert body["media_type"] == "STORIES" and body["image_url"].startswith("https://media.example.test/pub/")
    assert "video_url" not in body and "caption" not in body
    assert (
        len(store.puts) == 1 and store.puts[0].key.endswith(".jpg") and store.deletes == [store.puts[0].key]
    )
    assert str(home) not in json.dumps(rig.audit_events()) + text_of(
        await rig.call("publish_story_file", {"file_path": str(home / "nope.jpg"), "is_ai_generated": True})
    )


async def test_a_video_story_from_a_file_uses_the_story_limits(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    clip, long_clip = home / "story.mp4", home / "long.mp4"
    clip.write_bytes(build_mp4(Spec(seconds=30)))
    long_clip.write_bytes(build_mp4(Spec(seconds=61)))  # fine for a Reel, too long for a Story
    create, _, _ = _happy(fake_graph)
    rig, store, _host = _file_rig(canary, home)
    refused = await rig.call("publish_story_file", {"file_path": str(long_clip), "is_ai_generated": True})
    assert refused.is_error and t("publish.video_too_long", "en") in text_of(refused) and store.puts == []
    out = data(await rig.call("publish_story_file", {"file_path": str(clip), "is_ai_generated": True}))
    assert out["status"] == "done"
    body = _form(create)
    assert body["media_type"] == "STORIES" and body["video_url"].endswith(".mp4") and "image_url" not in body


async def test_story_file_refusals_upload_nothing(
    canary: str, home: Path, fake_graph: respx.MockRouter
) -> None:
    png, short = home / "s.png", home / "short.mp4"
    png.write_bytes(b"\x89PNG" + b"\0" * 50)
    short.write_bytes(build_mp4(Spec(seconds=1)))
    rig, store, host = _file_rig(canary, home)
    assert (await rig.call("publish_story_file", {"file_path": str(png), "is_ai_generated": True})).is_error
    short_result = await rig.call("publish_story_file", {"file_path": str(short), "is_ai_generated": True})
    assert short_result.is_error and t("publish.video_too_short", "en") in text_of(short_result)
    no_bucket, store2, _ = _file_rig(canary, home, env={})
    missing = await no_bucket.call("publish_story_file", {"file_path": str(png), "is_ai_generated": True})
    assert t("publish.bucket_not_configured", "en") in text_of(missing)
    assert store.puts == [] and store2.puts == [] and host.requests == [] and not fake_graph.calls


async def test_the_story_file_dry_run_uploads_nothing_and_hides_the_path(
    canary: str, home: Path, get_only_graph: respx.MockRouter
) -> None:
    photo = home / "private-story-name.jpg"
    photo.write_bytes(_jpeg(5))
    quota_route(get_only_graph)
    rig, store, host = _file_rig(canary, home)
    out = data(
        await rig.call(
            "publish_story_file", {"file_path": str(photo), "is_ai_generated": True, "dry_run": True}
        )
    )
    blob = json.dumps(out)
    assert out["status"] == "dry_run" and "private-story-name" not in blob and str(home) not in blob
    assert "24 hours" in out["preview"]["fields"]["story_note"]
    assert store.puts == [] and host.requests == []

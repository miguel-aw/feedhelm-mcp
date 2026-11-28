"""publish_reel from a public video URL: experimental, same guard, same executor, same continue path."""

import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, EXPERIMENTAL_TITLE
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data

URL = "https://media.example.test/reel.mp4"
ARGS = {"video_url": URL, "caption": "A short reel", "is_ai_generated": True}
CID = "17910000001"
MID = "17920000001"
SLOW = [("IN_PROGRESS", None)] * 3 + [("FINISHED", None)]


def _form(route: respx.Route, index: int = 0) -> dict[str, str]:
    raw = route.calls[index].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


def _happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption="A short reel", media_product_type="REELS")
    return create, publish


async def test_the_reel_tool_exists_only_with_the_capability(canary: str) -> None:
    on = {t_.name for t_ in await PublishToolRig(canary).tools()}
    off = {t_.name for t_ in await PublishToolRig(canary, write_capabilities=[]).tools()}
    assert "publish_reel" in on and "publish_reel" not in off


async def test_it_is_labelled_experimental_and_requires_the_flag(canary: str) -> None:
    tool = next(t_ for t_ in await PublishToolRig(canary).tools() if t_.name == "publish_reel")
    assert EXPERIMENTAL_TITLE in (tool.title or "") and EXPERIMENTAL in (tool.description or "")
    assert {"video_url", "is_ai_generated"} <= set(tool.input_schema["required"])
    assert "default" not in tool.input_schema["properties"]["is_ai_generated"]
    assert "continue_publish" in (tool.description or "")


async def test_the_container_body_is_a_reels_container_with_the_flag(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_reel", {**ARGS, "thumb_offset_ms": 1500}))
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    assert out["product_check"] == "yes"
    body = _form(create)
    assert body["media_type"] == "REELS" and body["is_ai_generated"] == "true"
    assert body["share_to_feed"] == "true" and body["thumb_offset"] == "1500"
    assert body["video_url"] == "https%3A%2F%2Fmedia.example.test%2Freel.mp4"
    assert create.call_count == 1 and publish.call_count == 1


async def test_a_reel_still_processing_returns_a_job_and_continue_publish_finishes_it(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    status_route(fake_graph, CID, SLOW)
    publish = publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="A short reel", media_product_type="REELS")
    rig = PublishToolRig(canary, publish_inline_budget_seconds=10)
    first = data(await rig.call("publish_reel", ARGS))
    assert first["status"] == "processing" and first["job_id"] and publish.call_count == 0
    out = data(await rig.call("continue_publish", {"job_id": first["job_id"]}))
    assert out["status"] == "done" and out["media_id"] == MID
    assert create.call_count == 1 and publish.call_count == 1


async def test_a_video_the_platform_refuses_says_the_plain_fix(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("ERROR", "Error: 2207026")])
    publish = publish_route(fake_graph, MID)
    out = data(await PublishToolRig(canary).call("publish_reel", ARGS))
    assert out["status"] == "failed" and t("fix.publish_video_format", "en") in out["message"]
    assert publish.call_count == 0


async def test_dry_run_shows_the_facts_and_posts_nothing(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph, usage=3, total=50)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_reel", {**ARGS, "dry_run": True, "share_to_feed": False}))
    fields = out["preview"]["fields"]
    assert out["status"] == "dry_run" and fields["url_host"] == "media.example.test"
    assert fields["caption_chars"] == len(ARGS["caption"]) and fields["is_ai_generated"] is True
    assert fields["share_to_feed"] is False and fields["quota_used"] == 3 and fields["quota_total"] == 50
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


async def test_a_private_video_url_is_refused_with_zero_graph_calls(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    result = await rig.call("publish_reel", {**ARGS, "video_url": "https://intranet.example.test/r.mp4"})
    assert result.is_error and not fake_graph.calls


async def test_two_identical_calls_make_one_job(canary: str, fake_graph: respx.MockRouter) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary)
    first = data(await rig.call("publish_reel", ARGS))
    second = data(await rig.call("publish_reel", ARGS))
    assert second["status"] == "duplicate" and second["job_id"] == first["job_id"]
    assert create.call_count == 1 and publish.call_count == 1


async def test_a_negative_thumb_offset_is_refused_by_the_schema(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    result = await PublishToolRig(canary).call("publish_reel", {**ARGS, "thumb_offset_ms": -1})
    assert result.is_error and not fake_graph.calls

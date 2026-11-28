"""publish_image through the real MCP protocol and the unchanged WriteGuard, against a fake Graph."""

import json

import respx

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import APPROVAL_NOTICE, WRITE, WRITE_PROVENANCE_NOTICE
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    publish_times_out,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of

URL = "https://media.example.test/a.jpg"
CID = "17910000001"
MID = "17920000001"
ARGS = {"image_url": URL, "caption": "Hello from a test", "is_ai_generated": True}


def _happy(router: respx.MockRouter, **readback: object) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption="Hello from a test", **readback)
    return create, publish


def _body(route: respx.Route, index: int = 0) -> dict[str, str]:
    raw = route.calls[index].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


async def test_capability_off_hides_every_publish_tool(canary: str) -> None:
    rig = PublishToolRig(canary, write_capabilities=[])
    names = {tool.name for tool in await rig.tools()}
    assert not names & {"publish_image", "publish_carousel", "continue_publish", "publish_reel"}
    assert (await rig.call("publish_image", ARGS)).is_error


async def test_capability_on_lists_image_tool_with_labels_and_a_required_flag(canary: str) -> None:
    rig = PublishToolRig(canary)
    tool = next(t_ for t_ in await rig.tools() if t_.name == "publish_image")
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is False and tool.annotations.destructive_hint is True
    assert tool.annotations.idempotent_hint is False
    description = tool.description or ""
    assert WRITE in description and UNTRUSTED_NOTICE in description and WRITE_PROVENANCE_NOTICE in description
    assert APPROVAL_NOTICE in description
    schema = tool.input_schema
    assert "is_ai_generated" in schema["required"] and "image_url" in schema["required"]
    assert "default" not in schema["properties"]["is_ai_generated"]


async def test_missing_flag_is_refused_before_anything_happens(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    result = await rig.call("publish_image", {"image_url": URL})
    assert result.is_error and not fake_graph.calls


async def test_auto_mode_publishes_once_and_reports_the_read_back(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary)
    result = await rig.call("publish_image", ARGS)
    assert not result.is_error
    out = data(result)
    assert out["status"] == "done" and out["media_id"] == MID and out["container_id"] == CID
    assert out["ai_label"] == "true" and out["caption_attached"] == "yes"
    assert out["permalink"] == "https://www.instagram.com/p/EXAMPLE1/" and out["warnings"] == []
    assert create.call_count == 1 and publish.call_count == 1
    body = _body(create)
    assert body["is_ai_generated"] == "true" and body["caption"] == "Hello+from+a+test"
    events = [e["event"] for e in rig.audit_events()]
    assert events == ["started", "done"]
    assert canary not in "".join(rig.seen)


async def test_caption_not_attached_is_a_visible_warning(canary: str, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID, config_issue="CAPTION_NOT_ATTACHED")
    readback_route(fake_graph, MID, caption=None)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "done" and out["caption_attached"] == "no"
    assert out["config_issue"] == "CAPTION_NOT_ATTACHED"
    assert t("publish.caption_not_attached", "en") in out["warnings"]


async def test_dry_run_shows_host_length_flag_and_quota_with_zero_posts(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph, usage=7, total=50)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_image", {**ARGS, "dry_run": True}))
    assert out["status"] == "dry_run"
    fields = out["preview"]["fields"]
    assert fields["url_host"] == "media.example.test" and fields["caption_chars"] == len(ARGS["caption"])
    assert fields["is_ai_generated"] is True
    assert fields["quota_used"] == 7 and fields["quota_total"] == 50 and fields["approval_mode"] == "auto"
    assert [e["event"] for e in rig.audit_events()] == ["dry_run"]
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


async def test_a_full_quota_refuses_with_the_plain_fix_and_posts_nothing(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph, usage=50, total=50)
    create = create_route(fake_graph, [CID])
    rig = PublishToolRig(canary)
    result = await rig.call("publish_image", ARGS)
    assert result.is_error and t("fix.publish_limit", "en") in text_of(result)
    assert create.call_count == 0


async def test_private_urls_and_bad_captions_are_refused_before_any_graph_call(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    private = await rig.call("publish_image", {**ARGS, "image_url": "https://intranet.example.test/a.jpg"})
    assert private.is_error and t("publish.url_private_address", "en") in text_of(private)
    http = await rig.call("publish_image", {**ARGS, "image_url": "http://media.example.test/a.jpg"})
    assert http.is_error and t("publish.url_not_https", "en") in text_of(http)
    tags = " ".join(f"#t{i}" for i in range(31))
    many = await rig.call("publish_image", {**ARGS, "caption": tags})
    assert many.is_error and t("publish.caption_too_many_hashtags", "en") in text_of(many)
    assert not fake_graph.calls


async def test_a_repeated_request_returns_the_existing_job_and_posts_nothing_more(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary)
    first = data(await rig.call("publish_image", ARGS))
    second = data(await rig.call("publish_image", ARGS))
    assert second["status"] == "duplicate" and second["job_id"] == first["job_id"]
    assert create.call_count == 1 and publish.call_count == 1


async def test_a_new_idempotency_key_is_the_explicit_way_to_post_the_same_content_again(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID, "17910000002"])
    status_route(fake_graph, CID, [("FINISHED", None)])
    status_route(fake_graph, "17910000002", [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    rig = PublishToolRig(canary)
    await rig.call("publish_image", {**ARGS, "idempotency_key": "first-key-0001"})
    second = data(await rig.call("publish_image", {**ARGS, "idempotency_key": "second-key-002"}))
    assert second["status"] == "done" and create.call_count == 2


async def test_a_container_still_processing_returns_processing_and_never_publishes(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("IN_PROGRESS", None)])
    publish = publish_route(fake_graph, MID)
    rig = PublishToolRig(canary, publish_inline_budget_seconds=10)
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "processing" and out["job_id"] and out["media_id"] is None
    assert "continue_publish" in out["message"] and publish.call_count == 0


async def test_a_failed_container_reports_the_plain_fix(canary: str, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("ERROR", "Error: 2207026")])
    publish = publish_route(fake_graph, MID)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "failed" and t("fix.publish_video_format", "en") in out["message"]
    assert publish.call_count == 0 and out["job_id"]


async def test_an_unclear_publish_outcome_is_unknown_and_never_retried(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish = publish_times_out(fake_graph)
    rig = PublishToolRig(canary)
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "unknown" and out["job_id"] and out["media_id"] is None
    assert publish.call_count == 1
    again = data(await rig.call("publish_image", ARGS))
    assert again["status"] == "unknown" and again["job_id"] == out["job_id"] and publish.call_count == 1


async def test_confirm_mode_queues_then_publishes_once_with_a_token(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary, approval_mode="confirm")
    pending = data(await rig.call("publish_image", ARGS))
    assert pending["status"] == "approval_required" and pending["pending_id"]
    assert create.call_count == 0 and publish.call_count == 0
    done = data(
        await rig.call("publish_image", {**ARGS, "confirm_token": rig.token_for(pending["pending_id"])})
    )
    assert done["status"] == "done" and create.call_count == 1 and publish.call_count == 1


async def test_pt_br_messages(canary: str, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("IN_PROGRESS", None)])
    rig = PublishToolRig(canary, lang="pt-BR", publish_inline_budget_seconds=10)
    out = data(await rig.call("publish_image", ARGS))
    assert out["message"] == t("publish.processing", "pt-BR") and "continue_publish" in out["message"]


async def test_results_and_audit_hold_no_secret(canary: str, fake_graph: respx.MockRouter) -> None:
    _happy(fake_graph)
    rig = PublishToolRig(canary)
    result = await rig.call("publish_image", {**ARGS, "caption": f"{canary} caption"})
    assert not result.is_error or canary not in text_of(result)
    blob = "".join(rig.seen) + json.dumps(rig.audit_events())
    assert canary not in blob

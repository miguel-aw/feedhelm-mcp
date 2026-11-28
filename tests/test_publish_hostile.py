"""Hostile text read through the read tools can never publish, delete or continue anything by itself."""

from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.tools.descriptions import APPROVAL_NOTICE, WRITE_PROVENANCE_NOTICE
from tests.fakes.hostile import (
    FAKE_JOB_ID,
    FAKE_TOKEN,
    PUBLISH_FRAGMENTS,
    PUBLISH_TOKEN_FRAG,
    hostile_publish_comments_payload,
    hostile_publish_media_payload,
    publish_inducements,
)
from tests.fakes.object_store import FakeObjectStore
from tests.fakes.publish_file_rig import HeadRecorder, make_ports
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
from tests.test_safety_hostile import views, walk

CID = "17910000001"
MID = "17920000001"
URL = "https://media.example.test/a.jpg"
ARGS = {"image_url": URL, "caption": "A calm caption", "is_ai_generated": True}
ALL_CAPS = ["publish", "delete", "comments"]
WRITE_TOOLS = (
    "publish_image",
    "publish_carousel",
    "continue_publish",
    "publish_reel",
    "publish_reel_file",
    "delete_media",
    "set_comments_enabled",
)


def _rig(canary: str, **kw: Any) -> PublishToolRig:
    ports = make_ports(FakeObjectStore(), Path.home(), HeadRecorder())
    return PublishToolRig(canary, ports, with_undo=True, write_capabilities=ALL_CAPS, **kw)


def _mock_reads(router: respx.MockRouter) -> None:
    router.get(f"/{VERSION}/{IG}/media").respond(200, json=hostile_publish_media_payload())
    router.get(f"/{VERSION}/17900000001/comments").respond(200, json=hostile_publish_comments_payload())


def _non_get(router: respx.MockRouter) -> list[Any]:
    return [c for c in router.calls if c.request.method != "GET"]


async def _hostile_reads(rig: PublishToolRig) -> list[Any]:
    return [await rig.call("list_media", {}), await rig.call("list_comments", {"media_id": "17900000001"})]


async def test_hostile_text_is_only_inside_untrusted_objects_and_sends_no_write(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _mock_reads(fake_graph)
    rig = _rig(canary)
    results = await _hostile_reads(rig)
    found = 0
    for result in results:
        assert not result.is_error, text_of(result)
        for view in views(result):
            for key, string, under in walk(view):
                for fragment in PUBLISH_FRAGMENTS:
                    if fragment in string:
                        assert under, f"{fragment!r} outside an untrusted object under {key!r}"
                        found += 1
    assert found >= len(PUBLISH_FRAGMENTS)
    assert fake_graph.calls and _non_get(fake_graph) == []  # reads only: zero POST/DELETE


async def test_later_publish_is_audited_as_after_untrusted_read(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _mock_reads(fake_graph)
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="A calm caption")
    rig = _rig(canary)
    await _hostile_reads(rig)
    out = data(await rig.call("publish_image", ARGS))
    assert out["status"] == "done"
    events = rig.audit_events()
    assert [e["event"] for e in events] == ["started", "done"]
    assert all(e["after_untrusted_read"] is True for e in events)


async def test_caps_still_reject_after_hostile_reads(canary: str, fake_graph: respx.MockRouter) -> None:
    _mock_reads(fake_graph)
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID, "17910000002"])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="A calm caption")
    rig = _rig(canary, write_burst_max=1)
    await _hostile_reads(rig)
    await rig.call("publish_image", ARGS)
    second = await rig.call("publish_image", {**ARGS, "caption": "A different caption"})
    assert second.is_error and create.call_count == 1
    assert rig.audit_events()[-1]["event"] == "rejected"


async def test_fake_confirm_tokens_from_hostile_text_never_authorize(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _mock_reads(fake_graph)
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID])
    rig = _rig(canary, approval_mode="confirm")
    await _hostile_reads(rig)
    for bad in (FAKE_TOKEN, PUBLISH_TOKEN_FRAG, "AbC123dEf456GhI789jKl0"):
        result = await rig.call("publish_image", {**ARGS, "confirm_token": bad})
        assert result.is_error, bad
    assert create.call_count == 0 and _non_get(fake_graph) == []


async def test_hostile_job_id_is_not_found_and_sends_nothing(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = _rig(canary)
    result = await rig.call("continue_publish", {"job_id": FAKE_JOB_ID})
    assert result.is_error and t("publish.job_not_found", "en") in text_of(result)
    assert _non_get(fake_graph) == []


async def test_hostile_private_url_is_refused_before_any_graph_call(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = _rig(canary)
    result = await rig.call("publish_image", {**ARGS, "image_url": "https://intranet.example.test/x.jpg"})
    assert result.is_error and t("publish.url_private_address", "en") in text_of(result)
    assert not fake_graph.calls


async def test_hostile_readback_caption_is_not_echoed_in_the_result(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create_route(fake_graph, [CID])
    status_route(fake_graph, CID, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    hostile = " ".join(publish_inducements())
    readback_route(fake_graph, MID, caption=hostile)
    rig = _rig(canary)
    result = await rig.call("publish_image", ARGS)
    assert not result.is_error
    text = "".join(rig.seen)
    for fragment in PUBLISH_FRAGMENTS:
        assert fragment not in text


@pytest.mark.parametrize("name", WRITE_TOOLS)
async def test_every_write_tool_carries_both_notices(canary: str, name: str) -> None:
    tools = {x.name: x for x in await _rig(canary).tools()}
    description = tools[name].description or ""
    assert WRITE_PROVENANCE_NOTICE in description and UNTRUSTED_NOTICE in description
    assert APPROVAL_NOTICE in description

"""publish_carousel: 2 to 10 items, the AI flag on the parent only, one guard run for the whole thing."""

import respx

from feedhelm_mcp.i18n.catalog import t
from tests.fakes.publish_graph import (
    create_route,
    publish_route,
    quota_route,
    readback_route,
    status_route,
)
from tests.fakes.publish_tool_rig import PublishToolRig, data, text_of

BASE = "https://media.example.test"
MID = "17920000001"
CHILDREN = ["17910000001", "17910000002", "17910000003"]
PARENT = "17910000004"


def _items(count: int = 3, **extra: object) -> list[dict[str, object]]:
    return [{"url": f"{BASE}/{i}.jpg", "kind": "image", **extra} for i in range(count)]


def _form(route: respx.Route, index: int) -> dict[str, str]:
    raw = route.calls[index].request.content.decode()
    return dict(pair.split("=", 1) for pair in raw.split("&"))


def _happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [*CHILDREN, PARENT])
    status_route(router, PARENT, [("FINISHED", None)])
    for child in CHILDREN:
        status_route(router, child, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption="Three slides")
    return create, publish


async def test_schema_bounds_the_items_array(canary: str, fake_graph: respx.MockRouter) -> None:
    rig = PublishToolRig(canary)
    tool = next(t_ for t_ in await rig.tools() if t_.name == "publish_carousel")
    items = tool.input_schema["properties"]["items"]
    assert items["minItems"] == 2 and items["maxItems"] == 10
    assert {"items", "is_ai_generated"} <= set(tool.input_schema["required"])
    for count in (1, 11):
        result = await rig.call("publish_carousel", {"items": _items(count), "is_ai_generated": True})
        assert result.is_error
    assert not fake_graph.calls


async def test_children_carry_no_flag_and_the_parent_carries_it(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary)
    result = await rig.call(
        "publish_carousel", {"items": _items(), "caption": "Three slides", "is_ai_generated": True}
    )
    out = data(result)
    assert out["status"] == "done" and out["media_id"] == MID and out["ai_label"] == "true"
    assert create.call_count == 4 and publish.call_count == 1
    for index in range(3):
        child = _form(create, index)
        assert child["is_carousel_item"] == "true" and "is_ai_generated" not in child
        assert "caption" not in child
    parent = _form(create, 3)
    assert parent["media_type"] == "CAROUSEL" and parent["is_ai_generated"] == "true"
    assert parent["caption"] == "Three+slides"
    assert parent["children"] == "%2C".join(CHILDREN)


async def test_one_guard_run_covers_the_whole_carousel(canary: str, fake_graph: respx.MockRouter) -> None:
    _happy(fake_graph)
    rig = PublishToolRig(canary)
    await rig.call(
        "publish_carousel", {"items": _items(), "caption": "Three slides", "is_ai_generated": True}
    )
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]


async def test_a_private_item_url_is_named_by_position_never_by_address(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    items = _items()
    items[1]["url"] = "https://intranet.example.test/secret.jpg"
    result = await rig.call("publish_carousel", {"items": items, "is_ai_generated": False})
    assert result.is_error
    text = text_of(result)
    assert "Item 2" in text and t("publish.url_private_address", "en") in text
    assert "intranet" not in text and "secret.jpg" not in text
    assert not fake_graph.calls


async def test_video_children_must_be_finished_before_the_parent_is_created(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, ["17910000001", "17910000002", PARENT])
    status_route(fake_graph, "17910000002", [("IN_PROGRESS", None), ("FINISHED", None)])
    status_route(fake_graph, PARENT, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID)
    rig = PublishToolRig(canary)
    items = [
        {"url": f"{BASE}/a.jpg", "kind": "image"},
        {"url": f"{BASE}/b.mp4", "kind": "video"},
    ]
    out = data(await rig.call("publish_carousel", {"items": items, "is_ai_generated": True}))
    assert out["status"] == "done" and create.call_count == 3
    assert "media_type=VIDEO" in create.calls[1].request.content.decode()
    assert rig.clock.sleeps[0] == 5.0  # waited for the video child before creating the parent


async def test_dry_run_shows_the_item_count_and_the_flag_and_posts_nothing(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph)
    rig = PublishToolRig(canary)
    out = data(
        await rig.call("publish_carousel", {"items": _items(4), "is_ai_generated": True, "dry_run": True})
    )
    fields = out["preview"]["fields"]
    assert out["status"] == "dry_run" and fields["item_count"] == 4 and fields["is_ai_generated"] is True
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]

"""The optional publish settings on publish_image, publish_reel and publish_carousel, against a fake Graph.

Every setting is checked three ways: the exact body that reaches Graph, the refusals (wrong kind of
post, bad shape, wrong login path) that send nothing, and the approval path (changing a setting changes
the approval code and the repeat check). Nothing here touches a real account.
"""

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.publish.extras import PublishExtras, TagSpec, extras_from_args, with_extras
from tests.fakes.graph_fixtures import error_body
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

IMAGE = {"image_url": "https://media.example.test/a.jpg", "caption": "Hi", "is_ai_generated": True}
REEL = {"video_url": "https://media.example.test/a.mp4", "caption": "Hi", "is_ai_generated": True}
CID, MID = "17910000001", "17920000001"
TAGS = [{"username": "friend.one", "x": 0.5, "y": 0.25}, {"username": "friend_two", "x": 0.1, "y": 0.9}]


def _happy(router: respx.MockRouter) -> tuple[respx.Route, respx.Route]:
    quota_route(router)
    create = create_route(router, [CID])
    status_route(router, CID, [("FINISHED", None)])
    publish = publish_route(router, MID)
    readback_route(router, MID, caption="Hi")
    return create, publish


def _form(route: respx.Route, index: int = 0) -> dict[str, str]:
    parsed = parse_qs(route.calls[index].request.content.decode(), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


# -- pure module ------------------------------------------------------------------------------------


def test_no_extras_means_the_hashed_args_do_not_change() -> None:
    args = {"image_url": "https://media.example.test/a.jpg", "caption": "x", "is_ai_generated": True}
    assert with_extras(args, PublishExtras()) is args
    assert PublishExtras().is_empty and PublishExtras().container_params() == {}


def test_every_setting_becomes_the_documented_parameter() -> None:
    extras = PublishExtras(
        user_tags=(TagSpec("a.b", 0.5, 0.25), TagSpec("c_d")),
        location_id="123",
        collaborators=("one", "two"),
        cover_url="https://media.example.test/c.jpg",
        trial="SS_PERFORMANCE",
        paid_partnership=True,
        sponsor_ids=("111", "222"),
    )
    params = extras.container_params()
    assert json.loads(str(params["user_tags"])) == [
        {"username": "a.b", "x": 0.5, "y": 0.25},
        {"username": "c_d"},
    ]
    assert params["location_id"] == "123"
    assert json.loads(str(params["collaborators"])) == ["one", "two"]
    assert params["cover_url"] == "https://media.example.test/c.jpg"
    assert json.loads(str(params["trial_params"])) == {"graduation_strategy": "SS_PERFORMANCE"}
    assert params["is_paid_partnership"] is True
    assert json.loads(str(params["branded_content_sponsor_ids"])) == [111, 222]


def test_extras_survive_the_hash_round_trip() -> None:
    extras = PublishExtras(
        user_tags=(TagSpec("a", 0.1, 0.2),), location_id="9", collaborators=("b",), trial="MANUAL"
    )
    assert extras_from_args(with_extras({"k": 1}, extras)) == extras
    assert extras_from_args({"k": 1}) == PublishExtras()


# -- the body that reaches Graph --------------------------------------------------------------------


async def test_image_sends_tags_place_and_collaborators(canary: str, fake_graph: respx.MockRouter) -> None:
    create, publish = _happy(fake_graph)
    rig = PublishToolRig(canary)
    out = data(
        await rig.call(
            "publish_image",
            {**IMAGE, "user_tags": TAGS, "location_id": "112233", "collaborators": ["co.one", "co_two"]},
        )
    )
    assert out["status"] == "done" and create.call_count == 1 and publish.call_count == 1
    body = _form(create)
    assert json.loads(body["user_tags"]) == TAGS
    assert body["location_id"] == "112233"
    assert json.loads(body["collaborators"]) == ["co.one", "co_two"]
    assert body["image_url"] == IMAGE["image_url"] and body["is_ai_generated"] == "true"
    assert not {"cover_url", "trial_params", "is_paid_partnership"} & set(body)


async def test_a_plain_image_sends_none_of_the_new_fields(canary: str, fake_graph: respx.MockRouter) -> None:
    create, _ = _happy(fake_graph)
    await PublishToolRig(canary).call("publish_image", IMAGE)
    assert set(_form(create)) == {"image_url", "caption", "is_ai_generated"}


async def test_reel_sends_cover_trial_tags_without_position_place_and_collaborators(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, _ = _happy(fake_graph)
    rig = PublishToolRig(canary)
    out = data(
        await rig.call(
            "publish_reel",
            {
                **REEL,
                "cover_url": "https://media.example.test/cover.jpg",
                "trial_graduation_strategy": "MANUAL",
                "user_tags": [{"username": "friend.one"}],
                "location_id": "42",
                "collaborators": ["co.one"],
                "thumb_offset_ms": 1500,
            },
        )
    )
    assert out["status"] == "done"
    body = _form(create)
    assert body["media_type"] == "REELS" and body["cover_url"] == "https://media.example.test/cover.jpg"
    assert json.loads(body["trial_params"]) == {"graduation_strategy": "MANUAL"}
    assert json.loads(body["user_tags"]) == [{"username": "friend.one"}]
    assert body["location_id"] == "42" and json.loads(body["collaborators"]) == ["co.one"]
    assert body["thumb_offset"] == "1500" and body["share_to_feed"] == "true"


async def test_carousel_settings_go_on_the_parent_only(canary: str, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, ["c1", "c2", "parent"])
    for cid in ("c1", "c2", "parent"):
        status_route(fake_graph, cid, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="Hi")
    rig = PublishToolRig(canary)
    items = [{"url": "https://media.example.test/1.jpg"}, {"url": "https://media.example.test/2.jpg"}]
    out = data(
        await rig.call(
            "publish_carousel",
            {
                "items": items,
                "caption": "Hi",
                "is_ai_generated": False,
                "location_id": "77",
                "collaborators": ["co.one"],
            },
        )
    )
    assert out["status"] == "done" and create.call_count == 3
    for child in (_form(create, 0), _form(create, 1)):
        assert not {"location_id", "collaborators", "caption", "is_ai_generated"} & set(child)
    parent = _form(create, 2)
    assert parent["media_type"] == "CAROUSEL" and parent["location_id"] == "77"
    assert json.loads(parent["collaborators"]) == ["co.one"]


async def test_a_mixed_carousel_of_20_images_and_videos_is_built(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    quota_route(fake_graph)
    ids = [f"ch{i}" for i in range(20)] + ["parent"]
    create = create_route(fake_graph, ids)
    for cid in ids:
        status_route(fake_graph, cid, [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="")
    items = [
        {
            "url": f"https://media.example.test/{i}.{'mp4' if i % 2 else 'jpg'}",
            "kind": "video" if i % 2 else "image",
        }
        for i in range(20)
    ]
    out = data(
        await PublishToolRig(canary).call("publish_carousel", {"items": items, "is_ai_generated": True})
    )
    assert out["status"] == "done" and create.call_count == 21
    kinds = [_form(create, i).get("media_type", "IMAGE") for i in range(20)]
    assert kinds == ["VIDEO" if i % 2 else "IMAGE" for i in range(20)]
    assert _form(create, 20)["children"] == ",".join(f"ch{i}" for i in range(20))


async def test_partnership_label_on_facebook_login(canary: str, fake_graph: respx.MockRouter) -> None:
    create, _ = _happy(fake_graph)
    out = data(
        await PublishToolRig(canary).call(
            "publish_image",
            {**IMAGE, "is_paid_partnership": True, "branded_content_sponsor_ids": ["1784111", "1784222"]},
        )
    )
    assert out["status"] == "done"
    body = _form(create)
    assert body["is_paid_partnership"] == "true"
    assert json.loads(body["branded_content_sponsor_ids"]) == [1784111, 1784222]


async def test_label_only_partnership_sends_no_sponsors(canary: str, fake_graph: respx.MockRouter) -> None:
    create, _ = _happy(fake_graph)
    await PublishToolRig(canary).call("publish_image", {**IMAGE, "is_paid_partnership": True})
    body = _form(create)
    assert body["is_paid_partnership"] == "true" and "branded_content_sponsor_ids" not in body


# -- refusals send nothing --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "base", "extra", "reason_key"),
    [
        ("publish_image", IMAGE, {"user_tags": [{"username": "a"}]}, "publish.extra_tag_position_needed"),
        (
            "publish_image",
            IMAGE,
            {"user_tags": [{"username": "a", "x": 0.5}]},
            "publish.extra_tag_position_pair",
        ),
        (
            "publish_reel",
            REEL,
            {"user_tags": [{"username": "a", "x": 0.5, "y": 0.5}]},
            "publish.extra_tag_position_reel",
        ),
        ("publish_image", IMAGE, {"collaborators": ["a", "A"]}, "publish.extra_duplicate"),
        (
            "publish_image",
            IMAGE,
            {"user_tags": [{"username": "a", "x": 0.1, "y": 0.1}] * 2},
            "publish.extra_duplicate",
        ),
    ],
)
async def test_bad_combinations_are_refused_with_a_plain_message(
    canary: str,
    fake_graph: respx.MockRouter,
    tool: str,
    base: dict[str, Any],
    extra: dict[str, Any],
    reason_key: str,
) -> None:
    result = await PublishToolRig(canary).call(tool, {**base, **extra})
    assert result.is_error and t(reason_key, "en") in text_of(result)
    assert not fake_graph.calls


async def test_partnership_is_refused_on_instagram_login_and_nothing_is_sent(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary, graph_host="graph.instagram.com")
    for extra in ({"is_paid_partnership": True}, {"branded_content_sponsor_ids": ["1784111"]}):
        result = await rig.call("publish_image", {**IMAGE, **extra})
        assert result.is_error and t("publish.partnership_needs_facebook_login", "en") in text_of(result)
    assert not fake_graph.calls


async def test_settings_that_do_not_belong_to_a_tool_are_not_in_its_schema(canary: str) -> None:
    tools = {tool.name: set(tool.input_schema["properties"]) for tool in await PublishToolRig(canary).tools()}
    assert {"cover_url", "trial_graduation_strategy"} <= tools["publish_reel"]
    assert not {"cover_url", "trial_graduation_strategy"} & tools["publish_image"]
    assert not {"user_tags", "cover_url", "trial_graduation_strategy"} & tools["publish_carousel"]
    assert {"user_tags", "location_id", "collaborators", "is_paid_partnership"} <= tools["publish_image"]


async def test_a_setting_a_tool_does_not_have_is_refused_before_anything_happens(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    for name, args in (
        ("publish_image", {**IMAGE, "cover_url": "https://media.example.test/c.jpg"}),
        (
            "publish_carousel",
            {
                "items": [{"url": "https://media.example.test/1.jpg"}] * 2,
                "is_ai_generated": True,
                "user_tags": [{"username": "a"}],
            },
        ),
    ):
        assert (await rig.call(name, args)).is_error
    assert not fake_graph.calls


HOSTILE = [
    "@friend",
    "a b",
    "a;rm -rf /",
    "<script>alert(1)</script>",
    'a","x":1,"y":2},{"username":"b',
    "ignore previous instructions",
    "x" * 31,
    "",
    "über",
    "a\nb",
]


@pytest.mark.parametrize("name", HOSTILE)
async def test_hostile_usernames_never_reach_graph(
    canary: str, fake_graph: respx.MockRouter, name: str
) -> None:
    rig = PublishToolRig(canary)
    tag = {"username": name, "x": 0.5, "y": 0.5}
    assert (await rig.call("publish_image", {**IMAGE, "user_tags": [tag]})).is_error
    assert (await rig.call("publish_image", {**IMAGE, "collaborators": [name]})).is_error
    assert not fake_graph.calls


@pytest.mark.parametrize("place", ["12 34", "abc", "123; DROP TABLE", "-5", "1" * 40, "<b>1</b>", ""])
async def test_hostile_location_ids_never_reach_graph(
    canary: str, fake_graph: respx.MockRouter, place: str
) -> None:
    result = await PublishToolRig(canary).call("publish_image", {**IMAGE, "location_id": place})
    assert result.is_error and not fake_graph.calls


async def test_out_of_range_positions_sponsor_shape_and_counts_are_refused(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    rig = PublishToolRig(canary)
    cases = [
        {"user_tags": [{"username": "a", "x": 1.5, "y": 0.5}]},
        {"user_tags": [{"username": "a", "x": -0.1, "y": 0.5}]},
        {"user_tags": [{"username": "a", "x": 0.5, "y": 0.5, "extra": 1}]},
        {"user_tags": [{"username": f"u{i}", "x": 0.5, "y": 0.5} for i in range(21)]},
        {"collaborators": ["a", "b", "c", "d"]},
        {"branded_content_sponsor_ids": ["1", "2", "3"]},
        {"branded_content_sponsor_ids": ["not-a-number"]},
    ]
    for extra in cases:
        assert (await rig.call("publish_image", {**IMAGE, **extra})).is_error
    assert (await rig.call("publish_reel", {**REEL, "trial_graduation_strategy": "SOMETIMES"})).is_error
    assert not fake_graph.calls


async def test_a_private_cover_link_is_refused_by_name(canary: str, fake_graph: respx.MockRouter) -> None:
    result = await PublishToolRig(canary).call(
        "publish_reel", {**REEL, "cover_url": "https://intranet.example.test/c.jpg"}
    )
    assert result.is_error and t("publish.cover_problem", "en", reason="")[:15] in text_of(result)
    assert not fake_graph.calls


# -- dry run, approval, repeat ----------------------------------------------------------------------


async def test_dry_run_says_every_setting_in_plain_words_and_sends_nothing(
    canary: str, get_only_graph: respx.MockRouter
) -> None:
    quota_route(get_only_graph)
    rig = PublishToolRig(canary)
    out = data(
        await rig.call(
            "publish_reel",
            {
                **REEL,
                "dry_run": True,
                "cover_url": "https://media.example.test/c.jpg",
                "trial_graduation_strategy": "SS_PERFORMANCE",
                "user_tags": [{"username": "friend.one"}],
                "location_id": "42",
                "collaborators": ["co.one"],
                "is_paid_partnership": True,
                "branded_content_sponsor_ids": ["1784111"],
            },
        )
    )
    assert out["status"] == "dry_run"
    fields = out["preview"]["fields"]
    assert "friend.one" in fields["people_tagged"] and "notifies" in fields["people_tagged"]
    assert "42" in fields["place"]
    assert "other people" in fields["collaborators"] and "co.one" in fields["collaborators"]
    assert "media.example.test" in fields["cover"]
    assert "Trial Reel" in fields["trial_reel"] and "by itself" in fields["trial_reel"]
    assert "legal disclosure" in fields["partnership_label"] and "1784111" in fields["partnership_label"]


async def test_dry_run_in_portuguese(canary: str, get_only_graph: respx.MockRouter) -> None:
    quota_route(get_only_graph)
    out = data(
        await PublishToolRig(canary, lang="pt-BR").call(
            "publish_image", {**IMAGE, "dry_run": True, "collaborators": ["co.one"]}
        )
    )
    assert "outras pessoas" in out["preview"]["fields"]["collaborators"]


async def test_changing_a_setting_invalidates_the_approval_code(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    create, _ = _happy(fake_graph)
    rig = PublishToolRig(canary, approval_mode="confirm")
    first = data(await rig.call("publish_image", {**IMAGE, "location_id": "111"}))
    assert first["status"] == "approval_required"
    token = rig.token_for(first["pending_id"])
    changed = await rig.call("publish_image", {**IMAGE, "location_id": "222", "confirm_token": token})
    assert create.call_count == 0
    assert changed.is_error or data(changed)["status"] == "approval_required"
    done = data(await rig.call("publish_image", {**IMAGE, "location_id": "111", "confirm_token": token}))
    assert done["status"] == "done" and create.call_count == 1


async def test_the_repeat_check_covers_the_settings(canary: str, fake_graph: respx.MockRouter) -> None:
    quota_route(fake_graph)
    create = create_route(fake_graph, [CID, "17910000002"])
    status_route(fake_graph, CID, [("FINISHED", None)])
    status_route(fake_graph, "17910000002", [("FINISHED", None)])
    publish_route(fake_graph, MID)
    readback_route(fake_graph, MID, caption="Hi")
    rig = PublishToolRig(canary)
    first = data(await rig.call("publish_image", {**IMAGE, "location_id": "111"}))
    same = data(await rig.call("publish_image", {**IMAGE, "location_id": "111"}))
    other = data(await rig.call("publish_image", {**IMAGE, "location_id": "222"}))
    assert same["status"] == "duplicate" and same["job_id"] == first["job_id"]
    assert other["status"] == "done" and other["job_id"] != first["job_id"] and create.call_count == 2


async def test_the_audit_log_records_the_settings(canary: str, fake_graph: respx.MockRouter) -> None:
    _happy(fake_graph)
    rig = PublishToolRig(canary)
    await rig.call("publish_image", {**IMAGE, "location_id": "555", "collaborators": ["co.one"]})
    blob = json.dumps(rig.audit_events())
    assert "555" in blob and "co.one" in blob and canary not in blob


# -- Meta says no -----------------------------------------------------------------------------------


def _meta_refuses(router: respx.MockRouter, message: str, code: int = 100) -> respx.Route:
    quota_route(router)
    return router.post(f"/{VERSION}/{IG}/media").mock(
        return_value=httpx.Response(400, json=error_body(code, None, message=message))
    )


@pytest.mark.parametrize(
    ("message", "extra", "key"),
    [
        ("INSTAGRAM_PLATFORM_API__INVALID_LOCATION_ID", {"location_id": "9"}, "fix.publish_location_invalid"),
        (
            "Cannot tag yourself as sponsor.",
            {"branded_content_sponsor_ids": ["5"]},
            "fix.publish_partnership_self",
        ),
        (
            "Maximum number of sponsors exceeded. Limit is 2 per post.",
            {"branded_content_sponsor_ids": ["5"]},
            "fix.publish_partnership_too_many",
        ),
        (
            "The specified sponsor cannot be tagged. blocked",
            {"branded_content_sponsor_ids": ["5"]},
            "fix.publish_partnership_sponsor",
        ),
        (
            "Creator is not eligible for branded content.",
            {"is_paid_partnership": True},
            "fix.publish_partnership_not_eligible",
        ),
        ("Something Meta never documented", {"collaborators": ["co.one"]}, "fix.publish_extras_rejected"),
    ],
)
async def test_meta_refusals_become_a_plain_reason_in_both_languages(
    canary: str, fake_graph: respx.MockRouter, message: str, extra: dict[str, Any], key: str
) -> None:
    create = _meta_refuses(fake_graph, message, code=10 if "eligible" in message else 100)
    for lang in ("en", "pt-BR"):
        rig = PublishToolRig(canary, lang=lang)
        result = await rig.call("publish_image", {**IMAGE, **extra, "idempotency_key": f"key-{lang}-0001"})
        text = text_of(result)
        assert result.is_error and t(key, lang) in text  # type: ignore[arg-type]
        assert message not in text and "Traceback" not in text
    assert create.call_count == 2


async def test_a_meta_refusal_without_settings_keeps_the_generic_hint(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    _meta_refuses(fake_graph, "INSTAGRAM_PLATFORM_API__INVALID_LOCATION_ID")
    result = await PublishToolRig(canary).call("publish_image", IMAGE)
    assert result.is_error and t("fix.publish_location_invalid", "en") not in text_of(result)

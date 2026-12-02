"""Insights breadth: the metric table, media breakdowns, and the plain list of allowed names."""

from typing import Any

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.services.insights_rules import (
    MEDIA_BREAKDOWN_METRICS,
    allowed_account_metrics,
    allowed_media_metrics,
    select_media_metrics,
)
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.insights import insights_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import account_insights_payload, media_insights_payload
from tests.mcp_harness import call_tool

MEDIA_ID = "17900000001"
INSIGHTS = f"/v27.0/{MEDIA_ID}/insights"
ACCOUNT_INSIGHTS = "/v27.0/1784000000/insights"


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        insights_specs(rt),
        redactor,
        version="0.3.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


def _navigation_payload() -> dict[str, object]:
    block = {
        "dimension_keys": ["story_navigation_action_type"],
        "results": [
            {"dimension_values": ["TAP_FORWARD"], "value": 7},
            {"dimension_values": ["TAP_EXIT"], "value": 2},
        ],
    }
    return {
        "data": [
            {"name": "navigation", "period": "lifetime", "total_value": {"value": 9, "breakdowns": [block]}}
        ]
    }


def test_the_current_names_from_meta_are_all_accepted_where_documented() -> None:
    for name in ("total_views", "reposts", "saved", "shares", "facebook_views", "views", "reach"):
        sel = select_media_metrics([name], "REELS", "v27.0")
        assert sel.send == (name,) and not sel.refused, name
    for name in ("replies", "link_clicks", "navigation", "reposts", "shares", "facebook_views"):
        assert select_media_metrics([name], "STORY", "v27.0").send == (name,), name
    assert select_media_metrics(["saved"], "STORY", "v27.0").refused[0].reason == "not_for_this_post_type"


def test_facebook_only_names_are_listed_only_on_facebook_login() -> None:
    on_fb = allowed_media_metrics("REELS", "v27.0", facebook_login=True)
    on_ig = allowed_media_metrics("REELS", "v27.0", facebook_login=False)
    assert {"total_views", "total_likes", "total_comments"} <= set(on_fb)
    assert not {"total_views", "total_likes", "total_comments"} & set(on_ig)
    assert "navigation" not in on_fb and "replies" not in on_fb  # Story only


def test_account_allowed_list_has_no_demographics_and_no_unlisted_names() -> None:
    names = allowed_account_metrics("v27.0")
    assert {"reach", "views", "accounts_engaged", "reposts", "saves", "shares"} <= set(names)
    assert not any("demographics" in n for n in names)
    # named in Meta's limitations but with no row in its metrics table: not offered
    assert "online_followers" not in names and "follower_count" not in names


def test_breakdown_sends_only_its_own_metric() -> None:
    assert MEDIA_BREAKDOWN_METRICS == {
        "action_type": "profile_activity",
        "story_navigation_action_type": "navigation",
    }
    sel = select_media_metrics(None, "STORY", "v27.0", breakdown="story_navigation_action_type")
    assert sel.send == ("navigation",) and not sel.refused
    sel = select_media_metrics(
        ["reach", "navigation"], "STORY", "v27.0", breakdown="story_navigation_action_type"
    )
    assert sel.send == ("navigation",)
    assert [(r.name, r.reason) for r in sel.refused] == [("reach", "breakdown_not_supported")]
    sel = select_media_metrics(None, "FEED", "v27.0", breakdown="story_navigation_action_type")
    assert sel.send == () and sel.refused[0].reason == "not_for_this_post_type"
    assert select_media_metrics(None, "FEED", "v27.0", breakdown="action_type").send == ("profile_activity",)


async def test_story_navigation_breakdown_end_to_end(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(INSIGHTS).respond(200, json=_navigation_payload())
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "STORY", "breakdown": "story_navigation_action_type"},
        )
    )
    params = route.calls[0].request.url.params
    assert params["metric"] == "navigation" and params["breakdown"] == "story_navigation_action_type"
    row = data["values"][0]
    assert (row["name"], row["value"], row["status"]) == ("navigation", 9, "ok")
    assert [(r["dimension"], r["value"]) for r in row["breakdown_rows"]] == [
        ("TAP_FORWARD", 7),
        ("TAP_EXIT", 2),
    ]


async def test_no_breakdown_means_no_breakdown_parameter_and_no_rows(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 4}))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "REELS", "metrics": ["reach"]},
        )
    )
    assert "breakdown" not in route.calls[0].request.url.params
    assert data["values"][0]["breakdown_rows"] is None


async def test_unknown_and_removed_media_metrics_list_the_allowed_ones_in_both_languages(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 1}))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {
                "media_id": MEDIA_ID,
                "product_type": "REELS",
                "metrics": ["reach", "online_followers", "plays"],
            },
        )
    )
    reasons = {r["name"]: r["reason"] for r in data["refused"]}
    assert reasons == {"online_followers": "unknown", "plays": "removed"}
    allowed = ", ".join(allowed_media_metrics("REELS", "v27.0"))
    assert t("tool.insights.allowed_media", "en", product_type="REELS", metrics=allowed) in data["notes"]
    pt_rt = ReadRuntime(
        Settings(ig_user_id="1784000000"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "pt-BR",
        token_source="env",
    )
    graph_redactor.register(meta_like_canary)
    fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 1}))
    pt = _data(
        await call_tool(
            _server(pt_rt, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "REELS", "metrics": ["online_followers"]},
        )
    )
    assert any("Números que dá para pedir" in n and allowed in n for n in pt["notes"])


async def test_all_refused_means_zero_http(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "FEED", "metrics": ["bogus_name", "impressions"]},
        )
    )
    assert len(fake_graph.calls) == 0
    assert data["values"] == [] and len(data["refused"]) == 2
    assert any("Numbers you can ask for" in n for n in data["notes"])


async def test_bad_breakdown_value_is_refused_before_any_request(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    result = await call_tool(
        _server(read_runtime, graph_redactor),
        "get_media_insights",
        {"media_id": MEDIA_ID, "product_type": "STORY", "breakdown": "follow_type"},
    )
    assert result.is_error and len(fake_graph.calls) == 0


async def test_account_unknown_names_list_the_allowed_ones(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(ACCOUNT_INSIGHTS).respond(200, json=account_insights_payload({"reach": 5}))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_account_insights",
            {"metrics": ["reach", "online_followers", "impressions"]},
        )
    )
    reasons = {r["name"]: r["reason"] for r in data["refused"]}
    assert reasons == {"online_followers": "unknown", "impressions": "removed"}
    allowed = ", ".join(allowed_account_metrics("v27.0"))
    assert t("tool.insights.allowed_account", "en", metrics=allowed) in data["notes"]

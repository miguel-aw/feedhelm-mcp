"""get_account_insights through the in-process MCP client and a fake Graph."""

from datetime import UTC, datetime
from typing import Any

import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, READ_ONLY
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.insights import insights_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import account_insights_payload, demographics_payload, error_body
from tests.mcp_harness import call_tool, list_tools

IG = "1784000000"
INSIGHTS = f"/v27.0/{IG}/insights"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
NOW_TS = int(NOW.timestamp())


def _rt(settings: Settings, redactor: Redactor, canary: str) -> ReadRuntime:
    redactor.register(canary)
    return ReadRuntime(settings, SecretStr(canary), redactor, "en", token_source="env", now=lambda: NOW)


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        insights_specs(rt),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


async def _call(
    read_settings: Settings, redactor: Redactor, canary: str, args: dict[str, Any] | None = None
) -> Any:
    rt = _rt(read_settings, redactor, canary)
    return await call_tool(_server(rt, redactor), "get_account_insights", args or {})


async def test_default_call_one_get_with_documented_params(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    route = fake_graph.get(INSIGHTS).respond(
        200,
        json=account_insights_payload(
            {"reach": 10, "views": 20, "accounts_engaged": 3, "total_interactions": 4}
        ),
    )
    data = _data(await _call(read_settings, graph_redactor, meta_like_canary))
    assert len(fake_graph.calls) == 1
    params = route.calls[0].request.url.params
    assert params["metric"] == "reach,views,accounts_engaged,total_interactions"
    assert params["period"] == "day"
    assert params["metric_type"] == "total_value"
    assert params["until"] == str(NOW_TS)
    assert params["since"] == str(NOW_TS - 7 * 86400)
    assert "breakdown" not in params
    assert "breakdowns" not in params
    assert data["allowlist_version"] == "v27.0"
    assert data["graph_version"] == "v27.0"
    assert data["since"].startswith("2026-11-13T12:00:00")
    assert data["until"].startswith("2026-11-20T12:00:00")
    assert {v["name"]: v["value"] for v in data["values"]}["reach"] == 10
    assert data["demographics"] is None


async def test_breakdown_parameter_and_rows(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    route = fake_graph.get(INSIGHTS).respond(
        200,
        json=account_insights_payload(
            {"reach": 10, "views": 20, "total_interactions": 4},
            breakdowns={"reach": ("media_product_type", {"REEL": 6, "POST": 4})},
        ),
    )
    data = _data(
        await _call(read_settings, graph_redactor, meta_like_canary, {"breakdown": "media_product_type"})
    )
    params = route.calls[0].request.url.params
    assert params["breakdown"] == "media_product_type"
    assert params["metric"] == "reach,views,total_interactions"
    assert params["metric_type"] == "total_value"
    reach = {v["name"]: v for v in data["values"]}["reach"]
    assert reach["breakdown_rows"] == [
        {"dimension": "REEL", "value": 6},
        {"dimension": "POST", "value": 4},
    ]
    assert [(r["name"], r["reason"]) for r in data["refused"]] == [
        ("accounts_engaged", "breakdown_not_supported")
    ]


async def test_demographics_second_request_lifetime_no_window(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    def respond(request: Any) -> Any:
        import httpx

        if request.url.params["metric"] == "follower_demographics":
            return httpx.Response(200, json=demographics_payload("age", {"18-24": 5, "25-34": 9}))
        return httpx.Response(200, json=account_insights_payload({"reach": 1}))

    route = fake_graph.get(INSIGHTS).mock(side_effect=respond)
    data = _data(await _call(read_settings, graph_redactor, meta_like_canary, {"demographics": "age"}))
    assert len(fake_graph.calls) == 2
    demo = [
        c.request.url.params for c in route.calls if c.request.url.params["metric"] == "follower_demographics"
    ]
    assert len(demo) == 1
    p = demo[0]
    assert p["period"] == "lifetime"
    assert p["metric_type"] == "total_value"
    assert p["timeframe"] == "this_month"
    assert p["breakdown"] == "age"
    assert "since" not in p
    assert "until" not in p
    assert data["demographics"]["rows"] == [
        {"dimension": "18-24", "value": 5},
        {"dimension": "25-34", "value": 9},
    ]


async def test_demographics_rows_capped_at_45(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    import httpx

    big = {f"city{i}": i + 1 for i in range(60)}

    def respond(request: Any) -> Any:
        if request.url.params["metric"].endswith("demographics"):
            return httpx.Response(
                200, json=demographics_payload("city", big, "engaged_audience_demographics")
            )
        return httpx.Response(200, json=account_insights_payload({"reach": 1}))

    fake_graph.get(INSIGHTS).mock(side_effect=respond)
    data = _data(
        await _call(
            read_settings,
            graph_redactor,
            meta_like_canary,
            {"demographics": "city", "audience": "engaged_audience", "timeframe": "this_week"},
        )
    )
    assert len(data["demographics"]["rows"]) == 45
    assert data["demographics"]["metric"] == "engaged_audience_demographics"


async def test_demographics_empty_is_no_data_with_note(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    import httpx

    def respond(request: Any) -> Any:
        if request.url.params["metric"] == "follower_demographics":
            return httpx.Response(200, json=demographics_payload("age", {}))
        return httpx.Response(200, json=account_insights_payload({"reach": 1}))

    fake_graph.get(INSIGHTS).mock(side_effect=respond)
    data = _data(await _call(read_settings, graph_redactor, meta_like_canary, {"demographics": "age"}))
    assert data["demographics"]["status"] == "no_data_yet"
    assert data["demographics"]["rows"] == []
    assert t("tool.account_insights.demographics_min_followers", "en") in data["notes"]


async def test_removed_metrics_zero_http(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    data = _data(
        await _call(
            read_settings, graph_redactor, meta_like_canary, {"metrics": ["impressions", "profile_views"]}
        )
    )
    assert len(fake_graph.calls) == 0
    assert data["values"] == []
    by = {r["name"]: r for r in data["refused"]}
    assert by["impressions"]["replacement"] == "views"
    assert by["profile_views"]["reason"] == "removed"
    assert t("tool.insights.use_views", "en") in data["notes"]


async def test_days_out_of_range_is_error_zero_http(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    for days in (0, 31):
        result = await _call(read_settings, graph_redactor, meta_like_canary, {"days": days})
        assert result.is_error
    assert len(fake_graph.calls) == 0


async def test_missing_metric_is_no_data_not_zero(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    fake_graph.get(INSIGHTS).respond(200, json=account_insights_payload({"reach": 5, "views": None}))
    data = _data(
        await _call(read_settings, graph_redactor, meta_like_canary, {"metrics": ["reach", "views"]})
    )
    values = {v["name"]: v for v in data["values"]}
    assert values["views"]["status"] == "no_data_yet"
    assert values["views"]["value"] is None
    assert values["reach"]["status"] == "ok"
    assert t("tool.insights.no_data_yet", "en") in data["notes"]


async def test_listing_labels_and_annotations(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    assert set(tools) == {"get_media_insights", "get_account_insights"}
    tool = tools["get_account_insights"]
    assert tool.title == "[EXPERIMENTAL] Account insights"
    assert tool.description is not None
    assert tool.description.startswith(EXPERIMENTAL)
    assert READ_ONLY in tool.description
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True


async def test_spec_flags(read_runtime: ReadRuntime) -> None:
    spec = next(s for s in insights_specs(read_runtime) if s.name == "get_account_insights")
    assert spec.experimental is True
    assert spec.read_only is True
    assert spec.permission == "instagram_manage_insights"


async def test_permission_error_names_permission(
    read_settings: Settings, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    fake_graph.get(INSIGHTS).respond(403, json=error_body(code=10, message="Permission denied"))
    result = await _call(read_settings, graph_redactor, meta_like_canary)
    assert result.is_error
    assert "instagram_manage_insights" in result.content[0].text

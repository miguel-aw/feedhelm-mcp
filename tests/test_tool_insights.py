"""get_media_insights through the in-process MCP client and a fake Graph."""

from typing import Any

import httpx
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings, load_settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.services.insights_rules import select_media_metrics
from feedhelm_mcp.tools.descriptions import EXPERIMENTAL, READ_ONLY
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.insights import insights_specs
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import error_body, media_insights_payload
from tests.mcp_harness import call_tool, list_tools, result_json

MEDIA_ID = "17900000001"
NODE = f"/v27.0/{MEDIA_ID}"
INSIGHTS = f"{NODE}/insights"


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


def _values(data: dict[str, Any]) -> dict[str, Any]:
    return {v["name"]: v for v in data["values"]}


async def test_product_type_given_one_request_no_period(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 1}))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "REELS"},
        )
    )
    assert len(fake_graph.calls) == 1
    params = route.calls[0].request.url.params
    assert params["metric"] == ",".join(select_media_metrics(None, "REELS", "v27.0").send)
    assert "period" not in params
    assert data["product_type"] == "REELS"
    assert data["product_type_guessed"] is False


async def test_product_type_read_first_on_facebook_host(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    node = fake_graph.get(NODE).respond(
        200, json={"id": MEDIA_ID, "media_type": "VIDEO", "media_product_type": "REELS"}
    )
    fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 1}))
    data = _data(
        await call_tool(_server(read_runtime, graph_redactor), "get_media_insights", {"media_id": MEDIA_ID})
    )
    assert len(fake_graph.calls) == 2
    assert node.calls[0].request.url.params["fields"] == "media_type,media_product_type"
    assert data["product_type"] == "REELS"
    assert data["product_type_guessed"] is False


async def test_product_type_guessed_when_absent(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(NODE).respond(200, json={"id": MEDIA_ID, "media_type": "VIDEO"})
    fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 1}))
    data = _data(
        await call_tool(_server(read_runtime, graph_redactor), "get_media_insights", {"media_id": MEDIA_ID})
    )
    assert data["product_type"] == "REELS"
    assert data["product_type_guessed"] is True


async def test_guess_image_is_feed_on_instagram_login_host(
    graph_redactor: Redactor, meta_like_canary: str
) -> None:
    graph_redactor.register(meta_like_canary)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/insights"):
            return httpx.Response(200, json=media_insights_payload({"reach": 1}))
        return httpx.Response(200, json={"id": MEDIA_ID, "media_type": "CAROUSEL_ALBUM"})

    rt = ReadRuntime(
        Settings(ig_user_id="1784000000", graph_host="graph.instagram.com"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "en",
        token_source="env",
        transport=httpx.MockTransport(handler),
    )
    data = _data(await call_tool(_server(rt, graph_redactor), "get_media_insights", {"media_id": MEDIA_ID}))
    assert seen[0].url.params["fields"] == "media_type"
    assert data["product_type"] == "FEED"
    assert data["product_type_guessed"] is True


async def test_removed_metric_zero_http(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "metrics": ["impressions"]},
        )
    )
    assert len(fake_graph.calls) == 0
    assert data["values"] == []
    assert data["refused"][0]["name"] == "impressions"
    assert data["refused"][0]["replacement"] == "views"
    assert t("tool.insights.use_views", "en") in data["notes"]


async def test_missing_values_are_no_data_not_zero(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(INSIGHTS).respond(
        200, json=media_insights_payload({"reach": 120, "views": 300, "likes": None}, total_value=("views",))
    )
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "FEED", "metrics": ["reach", "views", "likes"]},
        )
    )
    values = _values(data)
    assert (values["reach"]["value"], values["reach"]["status"]) == (120, "ok")
    assert (values["views"]["value"], values["views"]["status"]) == (300, "ok")
    assert (values["likes"]["value"], values["likes"]["status"]) == (None, "no_data_yet")
    assert data["data_delayed"] is True


async def test_empty_data_all_no_data_yet(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(INSIGHTS).respond(200, json={"data": []})
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "FEED"},
        )
    )
    assert all(v["status"] == "no_data_yet" and v["value"] is None for v in data["values"])
    assert t("tool.insights.no_data_yet", "en") in data["notes"]


async def test_story_code_10_not_enough_viewers(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(INSIGHTS).respond(400, json=error_body(10))
    result = await call_tool(
        _server(read_runtime, graph_redactor),
        "get_media_insights",
        {"media_id": MEDIA_ID, "product_type": "STORY"},
    )
    assert not result.is_error
    data = _data(result)
    assert data["not_enough_viewers"] is True
    assert t("tool.insights.not_enough_viewers", "en") in data["notes"]


async def test_feed_code_10_is_permission_error(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(INSIGHTS).respond(400, json=error_body(10))
    result = await call_tool(
        _server(read_runtime, graph_redactor),
        "get_media_insights",
        {"media_id": MEDIA_ID, "product_type": "FEED"},
    )
    assert result.is_error
    assert "instagram_manage_insights" in result_json(result)


async def test_result_versions(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(INSIGHTS).respond(200, json=media_insights_payload({"reach": 1}))
    data = _data(
        await call_tool(
            _server(read_runtime, graph_redactor),
            "get_media_insights",
            {"media_id": MEDIA_ID, "product_type": "FEED"},
        )
    )
    assert data["allowlist_version"] == "v27.0"
    assert data["graph_version"] == "v27.0"
    assert data["newer_than_allowlist"] is False


async def test_labels_and_schema(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tool = {x.name: x for x in await list_tools(_server(read_runtime, graph_redactor))}["get_media_insights"]
    assert (tool.title or "").startswith("[EXPERIMENTAL]")
    assert (tool.description or "").startswith(f"{EXPERIMENTAL} {READ_ONLY}")
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True
    props = tool.input_schema["properties"]
    assert "pattern" not in props["media_id"] and props["media_id"]["maxLength"] == 256
    assert "FEED" in str(tool.input_schema)
    assert "30" in str(props["metrics"])
    assert "pattern" not in str(props["metrics"]) and "maxLength" in str(props["metrics"])


async def test_bad_metric_name_rejected(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    result = await call_tool(
        _server(read_runtime, graph_redactor),
        "get_media_insights",
        {"media_id": MEDIA_ID, "metrics": ["reach&period=day"]},
    )
    assert result.is_error
    assert len(fake_graph.calls) == 0


async def test_missing_token_and_id(
    read_runtime_no_token: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    meta_like_canary: str,
) -> None:
    result = await call_tool(
        _server(read_runtime_no_token, graph_redactor), "get_media_insights", {"media_id": MEDIA_ID}
    )
    assert result.is_error
    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(Settings(), SecretStr(meta_like_canary), graph_redactor, "en", token_source="env")
    assert (
        await call_tool(_server(rt, graph_redactor), "get_media_insights", {"media_id": MEDIA_ID})
    ).is_error
    assert len(fake_graph.calls) == 0


def test_registry_includes_insights(read_runtime: ReadRuntime) -> None:
    names = {s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")}
    assert "get_media_insights" in names

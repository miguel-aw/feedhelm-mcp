"""verify_account and get_publishing_quota through the in-process MCP client and a fake Graph."""

import json
from typing import Any

import pytest
import respx

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.account import account_specs
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.graph_fixtures import error_body, ig_account_payload, publishing_limit_payload
from tests.mcp_harness import call_tool, list_tools, result_json

ACCOUNT = "/v27.0/1784000000"
QUOTA = "/v27.0/1784000000/content_publishing_limit"
DEBUG = "/v27.0/debug_token"


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        account_specs(rt),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


def _data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


async def test_verify_ok(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    route = fake_graph.get(ACCOUNT, params={"fields": "username,media_count"}).respond(
        200, json=ig_account_payload()
    )
    debug = fake_graph.get(DEBUG).respond(200, json={})
    result = await call_tool(_server(read_runtime, graph_redactor), "verify_account")
    assert not result.is_error
    data = _data(result)
    assert data["ok"] is True
    assert data["token_configured"] is True
    assert data["token_source"] == "env"
    assert data["ig_user_id_configured"] is True
    assert data["graph_version"] == "v27.0"
    assert data["graph_host"] == "graph.facebook.com"
    assert data["username"] == {"untrusted": True, "origin": "username", "text": "example_account"}
    assert data["media_count"] == 3
    assert data["untrusted_notice"] == UNTRUSTED_NOTICE
    assert "feedhelm verify" in data["next_step"]
    assert route.call_count == 1
    assert debug.call_count == 0


async def test_verify_invalid_token_is_data(
    read_runtime: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    meta_like_canary: str,
) -> None:
    fake_graph.get(ACCOUNT).respond(400, json=error_body(190, message=f"bad {meta_like_canary}"))
    result = await call_tool(_server(read_runtime, graph_redactor), "verify_account")
    assert not result.is_error
    data = _data(result)
    assert data["ok"] is False
    assert data["problem"] == t("fix.token_invalid", "en")
    assert data["support_details"].startswith("code 190")
    assert meta_like_canary not in result_json(result)


async def test_verify_no_token_zero_http(
    read_runtime_no_token: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("feedhelm_mcp.tools.account.keyring_importable", lambda: True)
    result = await call_tool(_server(read_runtime_no_token, graph_redactor), "verify_account")
    data = _data(result)
    assert data["ok"] is False
    assert data["missing"] == ["access_token"]
    assert data["token_configured"] is False
    assert data["problem"] == t("fix.token_missing", "en")
    assert len(fake_graph.calls) == 0


async def test_verify_no_ig_id_zero_http(
    fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    from pydantic import SecretStr

    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(Settings(), SecretStr(meta_like_canary), graph_redactor, "en", token_source="env")
    data = _data(await call_tool(_server(rt, graph_redactor), "verify_account"))
    assert data["missing"] == ["ig_user_id"]
    assert data["ig_user_id_configured"] is False
    assert len(fake_graph.calls) == 0


async def test_verify_both_missing(fake_graph: respx.MockRouter, graph_redactor: Redactor) -> None:
    rt = ReadRuntime(Settings(), None, graph_redactor, "en", token_source=None)
    data = _data(await call_tool(_server(rt, graph_redactor), "verify_account"))
    assert data["missing"] == ["access_token", "ig_user_id"]
    assert len(fake_graph.calls) == 0


async def test_verify_pt_br(
    read_settings: Settings,
    graph_redactor: Redactor,
    fake_graph: respx.MockRouter,
    meta_like_canary: str,
) -> None:
    from pydantic import SecretStr

    graph_redactor.register(meta_like_canary)
    rt = ReadRuntime(read_settings, SecretStr(meta_like_canary), graph_redactor, "pt-BR", token_source="env")
    fake_graph.get(ACCOUNT).respond(400, json=error_body(190))
    data = _data(await call_tool(_server(rt, graph_redactor), "verify_account"))
    assert data["problem"] == t("fix.token_invalid", "pt-BR")
    assert data["next_step"] == t("tool.verify_account.next_step", "pt-BR")
    assert data["next_step"] != t("tool.verify_account.next_step", "en")


async def test_verify_canary_absent_when_ok(
    read_runtime: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    meta_like_canary: str,
) -> None:
    fake_graph.get(ACCOUNT).respond(200, json=ig_account_payload(username=meta_like_canary))
    result = await call_tool(_server(read_runtime, graph_redactor), "verify_account")
    assert meta_like_canary not in result_json(result)


async def test_verify_annotations(read_runtime: ReadRuntime, graph_redactor: Redactor) -> None:
    tools = {tool.name: tool for tool in await list_tools(_server(read_runtime, graph_redactor))}
    tool = tools["verify_account"]
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.destructive_hint is False
    assert tool.annotations.idempotent_hint is True
    assert tool.annotations.open_world_hint is True
    assert (tool.description or "").startswith("Read-only.")
    assert UNTRUSTED_NOTICE in (tool.description or "")


def test_registry_includes_account_tools(read_runtime: ReadRuntime) -> None:
    from feedhelm_mcp.config.settings import load_settings

    names = [s.name for s in build_read_specs(read_runtime, load_settings(), "0.1.0")]
    assert {"verify_account", "get_publishing_quota"} <= set(names)


# --- get_publishing_quota ---


async def test_quota_uses_live_total(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(QUOTA, params={"fields": "config,quota_usage"}).respond(
        200, json=publishing_limit_payload(4, total=37)
    )
    result = await call_tool(_server(read_runtime, graph_redactor), "get_publishing_quota")
    data = _data(result)
    assert data["quota_usage"] == 4
    assert data["quota_total"] == 37
    assert data["quota_window_hours"] == 24
    assert data["remaining"] == 33
    assert data["reported_by_meta"] is True
    assert data["note"] is None


async def test_quota_remaining_never_negative(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(QUOTA).respond(200, json=publishing_limit_payload(40, total=37))
    data = _data(await call_tool(_server(read_runtime, graph_redactor), "get_publishing_quota"))
    assert data["remaining"] == 0


async def test_quota_empty_not_reported(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(QUOTA).respond(200, json={"data": []})
    data = _data(await call_tool(_server(read_runtime, graph_redactor), "get_publishing_quota"))
    assert data["quota_total"] is None
    assert data["remaining"] is None
    assert data["reported_by_meta"] is False
    assert data["note"] == t("tool.quota.not_reported", "en")
    assert "50" not in json.dumps(data)


async def test_quota_permission_error_fb(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    fake_graph.get(QUOTA).respond(400, json=error_body(10))
    result = await call_tool(_server(read_runtime, graph_redactor), "get_publishing_quota")
    assert result.is_error
    assert "instagram_content_publish" in result_json(result)


async def test_quota_permission_error_instagram_login(
    graph_redactor: Redactor, meta_like_canary: str
) -> None:
    import httpx
    from pydantic import SecretStr

    graph_redactor.register(meta_like_canary)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "graph.instagram.com"
        return httpx.Response(400, json=error_body(10))

    rt = ReadRuntime(
        Settings(ig_user_id="1784000000", graph_host="graph.instagram.com"),
        SecretStr(meta_like_canary),
        graph_redactor,
        "en",
        token_source="env",
        transport=httpx.MockTransport(handler),
    )
    result = await call_tool(_server(rt, graph_redactor), "get_publishing_quota")
    assert result.is_error
    assert "instagram_business_content_publish" in result_json(result)


async def test_quota_no_token(
    read_runtime_no_token: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    result = await call_tool(_server(read_runtime_no_token, graph_redactor), "get_publishing_quota")
    assert result.is_error
    assert t("fix.token_missing", "en") in result_json(result)
    assert len(fake_graph.calls) == 0


async def test_quota_spec_flags(read_runtime: ReadRuntime) -> None:
    spec = {s.name: s for s in account_specs(read_runtime)}["get_publishing_quota"]
    assert (spec.read_only, spec.idempotent, spec.open_world) == (True, True, True)
    assert spec.untrusted_output is False
    assert spec.permission == "instagram_content_publish"


@pytest.mark.parametrize("name", ["verify_account", "get_publishing_quota"])
async def test_only_get_requests(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, name: str
) -> None:
    fake_graph.get(ACCOUNT).respond(200, json=ig_account_payload())
    fake_graph.get(QUOTA).respond(200, json=publishing_limit_payload(1))
    await call_tool(_server(read_runtime, graph_redactor), name)
    assert {c.request.method for c in fake_graph.calls} == {"GET"}


async def test_verify_no_token_and_no_keyring_says_so(
    read_runtime_no_token: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("feedhelm_mcp.tools.account.keyring_importable", lambda: False)
    result = await call_tool(_server(read_runtime_no_token, graph_redactor), "verify_account")
    assert _data(result)["problem"] == t("fix.token_missing_no_keyring", "en")


def test_verify_next_step_points_to_doctor_for_missing_permissions_in_both_languages() -> None:
    for lang in ("en", "pt-BR"):
        assert "feedhelm doctor" in t("tool.verify_account.next_step", lang)
        assert "feedhelm verify" in t("tool.verify_account.next_step", lang)

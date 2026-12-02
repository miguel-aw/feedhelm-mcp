"""Strict input shapes: one plain message in both languages, before any Graph call, never an echo."""

from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.compose import build_autoreply_tool_deps, build_schedule_deps
from feedhelm_mcp.i18n.catalog import MESSAGES, t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.discovery import discovery_specs
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish_extras import UserTag
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.shapes import check_shapes
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.writes import build_write_specs
from tests.fakes.schedule_rig import schedule_rig
from tests.mcp_harness import call_tool, list_tools, result_json

HOSTILE = "foo; bar <b>\n‮{{x}}"
TOO_LONG = "a" * 5000
ALL_CAPABILITIES = ["publish", "comments", "messages", "delete", "collaboration"]
# (tool, argument) pairs that carry a strict shape; the second value is a valid example.
CASES: dict[tuple[str, str], str] = {
    ("get_public_business_profile", "username"): "some.user_1",
    ("list_media", "after"): "abc123=",
    ("get_media", "media_id"): "17890000000000001",
    ("get_container_status", "container_id"): "17890000000000001",
    ("list_comments", "media_id"): "17890000000000001",
    ("list_comment_replies", "comment_id"): "17890000000000001",
    ("get_mention", "mention_id"): "17890000000000001",
    ("get_media_insights", "media_id"): "17890000000000001",
    ("get_media_insights", "metrics"): "reach",
    ("get_account_insights", "metrics"): "reach",
    ("continue_publish", "job_id"): "0123456789abcdef0123456789abcdef",
    ("list_tagged_media", "after"): "abc123=",
    ("list_collaboration_invites", "after"): "abc123=",
    ("list_collaborative_media", "after"): "abc123=",
    ("read_conversation", "conversation_id"): "aWdfZG06MTIz",
    ("cancel_scheduled", "schedule_id"): "0123456789abcdef0123456789abcdef",
    ("reply_to_comment", "comment_id"): "17890000000000001",
    ("delete_comment", "comment_id"): "17890000000000001",
    ("set_comment_hidden", "comment_id"): "17890000000000001",
    ("delete_media", "media_id"): "17890000000000001",
    ("set_comments_enabled", "media_id"): "17890000000000001",
    ("send_dm_reply", "conversation_id"): "aWdfZG06MTIz",
    ("respond_to_collaboration_invite", "media_id"): "17890000000000001",
    ("publish_image", "confirm_token"): "abcDEF_-1",
    ("publish_image", "idempotency_key"): "request-0001",
    ("publish_image", "location_id"): "123456",
    ("publish_image", "collaborators"): "some.user_1",
    ("publish_image", "branded_content_sponsor_ids"): "123456",
    ("publish_image", "user_tags"): "some.user_1",
}


async def _all_specs(tmp_path: Path, canary: str) -> list[ToolSpec]:
    from feedhelm_mcp.config.settings import load_settings
    from feedhelm_mcp.tools.registry import build_read_specs

    async with schedule_rig(tmp_path, canary, write_capabilities=ALL_CAPABILITIES) as rig:
        loaded = load_settings(
            overrides={"write_capabilities": ALL_CAPABILITIES, "ig_user_id": rig.settings.ig_user_id}
        )
        write = build_write_specs(
            rig.rt,
            rig.stack.guard,
            loaded.settings,
            publish_deps=rig.stack.deps,
            file_ports=rig.stack.file_ports,
            schedule_deps=build_schedule_deps(rig.stack),
            autoreply_deps=build_autoreply_tool_deps(rig.stack),
        )
        return build_read_specs(rig.rt, loaded, "0.3.0", extra=write, safety=rig.stack.safety)


def _args(tool: str, name: str, value: str) -> dict[str, Any]:
    if name == "user_tags":
        return {name: [UserTag.model_construct(username=value)]}
    if name in ("collaborators", "branded_content_sponsor_ids", "metrics"):
        return {name: [value]}
    return {name: value}


async def test_every_shaped_argument_refuses_hostile_text_plainly(tmp_path: Path, canary: str) -> None:
    specs = {spec.name: spec for spec in await _all_specs(tmp_path, canary)}
    for (tool, name), good in CASES.items():
        fn = specs[tool].fn
        check_shapes(fn, _args(tool, name, good))  # a valid value passes
        for bad in (HOSTILE, TOO_LONG, "", " "):
            with pytest.raises(ToolProblem) as caught:
                check_shapes(fn, _args(tool, name, bad))
            assert caught.value.key.startswith("tool.shape.")
            for lang in ("en", "pt-BR"):
                text = t(caught.value.key, lang, **caught.value.fields)
                assert "foo" not in text and "{" not in text and "‮" not in text
                assert "Nothing" in text or "Nada" in text


async def test_no_tool_schema_carries_a_raw_pattern(tmp_path: Path, canary: str) -> None:
    specs = await _all_specs(tmp_path, canary)
    server = build_server(specs, Redactor(), "0.3.0")
    for tool in await list_tools(server):
        assert "pattern" not in str(tool.input_schema), tool.name


def test_every_shape_message_exists_in_both_languages() -> None:
    keys = [k for k in MESSAGES if k.startswith("tool.shape.")]
    assert len(keys) == 9
    for key in keys:
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"]


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
async def test_profile_username_through_the_protocol_is_plain_and_sends_nothing(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, lang: str
) -> None:
    rt = read_runtime
    server = build_server(
        discovery_specs(rt),
        graph_redactor,
        version="0.3.0",
        lifespan=rt.session,
        error_text=make_error_text(lang, rt.settings.graph_host),  # type: ignore[arg-type]
    )
    for bad in ("foo; bar", "x" * 31, "x" * 255, "@name"):
        result = await call_tool(server, "get_public_business_profile", {"username": bad})
        assert result.is_error
        text = result_json(result)
        assert "String should match" not in text and "validation error" not in text.lower()
        assert "foo" not in text and "@name" not in text
        expected = t("tool.shape.username", lang, param="username")  # type: ignore[arg-type]
        assert expected in text
    assert fake_graph.calls.call_count == 0
    assert [tool.name for tool in await list_tools(server)]


async def test_a_long_hostile_string_is_stopped_by_the_schema_not_echoed(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor
) -> None:
    rt = read_runtime
    server = build_server(discovery_specs(rt), graph_redactor, version="0.3.0", lifespan=rt.session)
    result = await call_tool(server, "get_public_business_profile", {"username": "z" * 5000})
    assert result.is_error
    assert fake_graph.calls.call_count == 0

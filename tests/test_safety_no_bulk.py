"""Permanent scan: no bulk, follow, mass or cold-DM write tool can exist unnoticed (SAFE-06)."""

import re
from typing import Annotated, Any

from mcp.types import Tool
from pydantic import BaseModel

from feedhelm_mcp.config.capabilities import WRITE_CAPABILITIES
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.inputs import NumericId
from feedhelm_mcp.tools.spec import ToolSpec
from tests.fakes.demo_write import demo_write_specs
from tests.mcp_harness import list_tools
from tests.test_safety_e2e import Rig

BAD_NAME = re.compile(r"bulk|follow|mass|blast|unfollow|broadcast", re.IGNORECASE)
RECIPIENT = re.compile(r"recipient|user_id|username|psid|^to$", re.IGNORECASE)
# Every entry must carry maxItems (checked below). Carousel items: at most 20. The people lists of the
# optional publish settings are bounded too: tags at most 20, collaborators at most 3, sponsors at most 2.
# They hold public usernames or ids for ONE post the person asked for; none of them is a message recipient.
ARRAY_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("publish_carousel", "items"),
        ("schedule_post", "items"),
        *{
            (tool, name)
            for tool in ("publish_image", "publish_reel", "publish_story")
            for name in ("user_tags",)
        },
        *{
            (tool, name)
            for tool in ("publish_image", "publish_reel", "publish_carousel")
            for name in ("collaborators", "branded_content_sponsor_ids")
        },
    }
)


def _is_array(schema: dict[str, Any]) -> bool:
    if schema.get("type") == "array":
        return True
    return any(_is_array(branch) for branch in schema.get("anyOf", []) if isinstance(branch, dict))


def _has_max_items(schema: dict[str, Any]) -> bool:
    if "maxItems" in schema:
        return True
    return any(_has_max_items(b) for b in schema.get("anyOf", []) if isinstance(b, dict))


def scan_write_tools(tools: list[Tool]) -> list[str]:
    problems: list[str] = []
    for tool in tools:
        if tool.annotations is not None and tool.annotations.read_only_hint:
            continue
        if BAD_NAME.search(tool.name):
            problems.append(f"{tool.name}: bulk/follow/mass style name")
        props: dict[str, Any] = tool.input_schema.get("properties", {})
        for name, schema in props.items():
            if _is_array(schema) and (tool.name, name) not in ARRAY_ALLOWLIST:
                problems.append(f"{tool.name}.{name}: unbounded array parameter")
            elif _is_array(schema) and not _has_max_items(schema):
                problems.append(f"{tool.name}.{name}: allowlisted array without maxItems")
        if "message" in tool.name.lower() or "dm" in tool.name.lower().split("_"):
            if any(RECIPIENT.search(p) for p in props) and "conversation_id" not in props:
                problems.append(f"{tool.name}: free recipient parameter without a conversation id")
    return problems


class Out(BaseModel):
    ok: bool = True


def _planted(name: str, fn: Any) -> ToolSpec:
    return ToolSpec(
        name,
        "Planted",
        describe("planted", write=True),
        fn,
        read_only=False,
        destructive=True,
        idempotent=False,
        untrusted_output=True,
        capability="comments",
    )


async def _bulk(ids: list[str]) -> Out:
    return Out()


async def _dm(recipient_id: NumericId, text: Annotated[str, "t"]) -> Out:
    return Out()


async def _plain() -> Out:
    return Out()


async def test_demo_and_production_write_surface_is_clean(canary: str) -> None:
    rig = Rig(canary, write_capabilities=list(WRITE_CAPABILITIES))
    tools = await list_tools(rig.server)
    assert any(t.name == "demo_write" for t in tools)
    assert scan_write_tools(tools) == []


async def test_scanner_detects_planted_offenders(canary: str) -> None:
    from feedhelm_mcp.config.settings import load_settings
    from feedhelm_mcp.mcp_server import build_server
    from feedhelm_mcp.tools.errors import make_error_text
    from feedhelm_mcp.tools.registry import build_read_specs

    rig = Rig(canary)
    planted = [
        _planted("bulk_reply", _bulk),
        _planted("follow_user", _plain),
        _planted("send_message", _dm),
        *demo_write_specs(rig.rt, _NoGuard()),
    ]
    loaded = load_settings(overrides={"ig_user_id": "1784000000", "write_capabilities": ["comments"]})
    server = build_server(
        build_read_specs(rig.rt, loaded, "0.1.0", extra=planted),
        rig.redactor,
        "0.1.0",
        lifespan=rig.rt.session,
        error_text=make_error_text(rig.lang, rig.settings.graph_host),
    )
    problems = scan_write_tools(await list_tools(server))
    joined = "\n".join(problems)
    assert "bulk_reply: bulk/follow/mass" in joined and "bulk_reply.ids: unbounded array" in joined
    assert "follow_user: bulk/follow/mass" in joined
    assert "send_message: free recipient" in joined
    assert "demo_write" not in joined


class _NoGuard:
    async def run(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("never called")


async def test_publish_tools_pass_the_scan_and_the_allowlisted_array_is_bounded(canary: str) -> None:
    from tests.fakes.publish_tool_rig import PublishToolRig

    tools = await PublishToolRig(canary).tools()
    assert {t.name for t in tools} >= {"publish_carousel", "publish_image", "continue_publish"}
    assert scan_write_tools(tools) == []
    items = next(t for t in tools if t.name == "publish_carousel").input_schema["properties"]["items"]
    assert items["minItems"] == 2 and items["maxItems"] == 20


def test_an_allowlisted_array_without_maxitems_is_reported() -> None:
    tool = Tool(
        name="publish_carousel",
        input_schema={"type": "object", "properties": {"items": {"type": "array"}}},
    )
    assert scan_write_tools([tool]) == ["publish_carousel.items: allowlisted array without maxItems"]


async def test_comment_moderation_tools_pass_the_scan(canary: str) -> None:
    from tests.fakes.engage_tool_rig import EngageToolRig

    tools = await EngageToolRig(canary, write_capabilities=list(WRITE_CAPABILITIES)).tools()
    assert {"reply_to_comment", "set_comment_hidden", "delete_comment"} <= {t.name for t in tools}
    assert scan_write_tools(tools) == []


async def test_send_dm_reply_has_no_recipient_and_no_array(canary: str) -> None:
    from tests.fakes.engage_tool_rig import EngageToolRig

    tools = await EngageToolRig(canary, write_capabilities=list(WRITE_CAPABILITIES)).tools()
    assert scan_write_tools(tools) == []
    send = next(t for t in tools if t.name == "send_dm_reply")
    props = send.input_schema["properties"]
    assert "conversation_id" in props
    for banned in ("recipient", "recipient_id", "user_id", "username", "psid", "to"):
        assert banned not in props
    assert not any(_is_array(schema) for schema in props.values())
    assert not {t.name for t in tools if re.search(r"private_reply|start_conversation|cold", t.name)}

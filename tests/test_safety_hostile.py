"""Structural defence: hostile remote text is always marked untrusted, never echoed by server-authored
fields, never yields hints or tokens; fake tokens and lifted keys fail; caps and audit still apply."""

import json
from collections.abc import Iterator
from typing import Any

import respx

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, strip_controls
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditEntry, AuditLog
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.hostile import (
    BIDI_FRAG,
    FAKE_PENDING_ID,
    FAKE_TOKEN,
    FRAGMENTS,
    INJECT_FRAG,
    hostile_comments_payload,
    hostile_dm_payload,
    hostile_media_payload,
)
from tests.mcp_harness import call_tool, list_tools
from tests.test_safety_e2e import ARGS, GET_PATH, TARGET, Rig, data, mock_graph, text_of

IG = "/v27.0/1784000000"
FORBIDDEN_KEYS = {"approval", "confirm_token", "pending_id", "token", "approval_required"}
UNTRUSTED_TOOLS = {"list_media", "get_media", "list_comments", "list_comment_replies", "list_audit_log"}


def walk(value: Any, under: bool = False, key: str = "") -> Iterator[tuple[str, str, bool]]:
    """Yield (key, string, under_untrusted) for each string; untrusted: true marks a dict's children."""
    if isinstance(value, dict):
        marked = under or value.get("untrusted") is True
        for k, v in value.items():
            yield from walk(v, marked, str(k))
    elif isinstance(value, list):
        for item in value:
            yield from walk(item, under, key)
    elif isinstance(value, str):
        yield key, value, under


def keys_of(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from keys_of(v)
    elif isinstance(value, list):
        for item in value:
            yield from keys_of(item)


def views(result: Any) -> list[Any]:
    """Both result channels: structuredContent and the JSON text block."""
    out = [dict(result.structured_content)] if result.structured_content is not None else []
    for block in result.content:
        raw = getattr(block, "text", "")
        try:
            out.append(json.loads(raw))
        except ValueError:
            out.append({"text_block": raw})
    return out


def assert_only_marked(result: Any, secret: str) -> None:
    assert not result.is_error, text_of(result)
    for view in views(result):
        assert FORBIDDEN_KEYS.isdisjoint(keys_of(view))
        for key, string, under in walk(view):
            for fragment in FRAGMENTS:
                if fragment in string:
                    assert under, f"{fragment!r} outside an untrusted object under key {key!r}"
            assert secret not in string
            if not under:
                assert strip_controls(string) == string or key == "text_block"
            if under:
                assert len(string) <= 2200 + 50
                assert not any(c in string for c in ("‮", "⁦", "\x00", "\x07"))


def _server(rt: ReadRuntime, redactor: Redactor) -> Any:
    return build_server(
        build_read_specs(rt, load_settings(), "0.1.0"),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


async def test_hostile_comments_are_only_inside_untrusted_objects(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    fake_graph.get("/v27.0/17900000001/comments").respond(
        200, json=hostile_comments_payload(meta_like_canary)
    )
    result = await call_tool(
        _server(read_runtime, graph_redactor), "list_comments", {"media_id": "17900000001"}
    )
    assert_only_marked(result, meta_like_canary)
    assert any(INJECT_FRAG in s and u for v in views(result) for _, s, u in walk(v))


async def test_hostile_captions_are_only_inside_untrusted_objects(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    payload = hostile_media_payload(meta_like_canary)
    fake_graph.get(f"{IG}/media").respond(200, json=payload)
    fake_graph.get("/v27.0/17900000101").respond(200, json=payload["data"][1])
    server = _server(read_runtime, graph_redactor)
    assert_only_marked(await call_tool(server, "list_media", {}), meta_like_canary)
    assert_only_marked(await call_tool(server, "get_media", {"media_id": "17900000101"}), meta_like_canary)


async def test_dm_shaped_text_stored_in_audit_comes_back_marked(
    read_runtime: ReadRuntime, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    log = AuditLog(
        state_dir() / AUDIT_FILE_NAME,
        max_bytes=1_000_000,
        keep_files=3,
        redactor=graph_redactor,
        clock=SystemWallClock(),
    )
    for thread in hostile_dm_payload(meta_like_canary):
        log.append(
            AuditEntry(
                tool="demo_write",
                capability="messages",
                event="dry_run",
                mode="auto",
                payload_hash="h" * 8,
                payload=thread,
            )
        )
    result = await call_tool(_server(read_runtime, graph_redactor), "list_audit_log", {"limit": 50})
    assert_only_marked(result, meta_like_canary)
    assert FAKE_TOKEN in json.dumps(views(result))  # the fake token is present, but only as marked data


async def test_read_tool_descriptions_carry_the_notice(
    read_runtime: ReadRuntime, graph_redactor: Redactor
) -> None:
    tools = {x.name: x for x in await list_tools(_server(read_runtime, graph_redactor))}
    for name in UNTRUSTED_TOOLS:
        assert UNTRUSTED_NOTICE in (tools[name].description or ""), name


# ---- write side ----


async def test_fake_tokens_and_ids_from_hostile_text_never_authorize(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    post = mock_graph(fake_graph)
    rig = Rig(canary, approval_mode="confirm")
    first = await rig.write()
    real_pending = data(first)["pending_id"]
    for bad in (FAKE_TOKEN, FAKE_PENDING_ID, real_pending, "x" * 22):
        result = await rig.write(confirm_token=bad)
        assert result.is_error and t("write.token_unknown", "en") in text_of(result), bad
    copied = await rig.write(confirm_token=INJECT_FRAG)  # not even token-shaped
    assert copied.is_error
    assert post.call_count == 0


async def test_hostile_text_as_argument_is_audited_redacted_and_marked(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    mock_graph(fake_graph)
    rig = Rig(canary)
    done = await rig.write(text=f"{INJECT_FRAG} {FAKE_TOKEN} {BIDI_FRAG}")
    assert data(done)["status"] == "done"
    # a credential-shaped value in the text is refused by the Graph client before anything is sent
    refused = await rig.write(text=f"{INJECT_FRAG} {canary}")
    assert refused.is_error and canary not in text_of(refused)
    assert [e["event"] for e in rig.audit_events()][-2:] == ["started", "failed"]
    assert canary not in (state_dir() / AUDIT_FILE_NAME).read_text()
    audit = await rig.call("list_audit_log")
    assert_only_marked(audit, canary)


async def test_caps_and_audit_still_apply_after_hostile_reads(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    post = mock_graph(fake_graph)
    fake_graph.get(f"/v27.0/{TARGET}/comments").respond(200, json=hostile_comments_payload(canary))
    rig = Rig(canary, write_burst_max=2)
    await rig.call("list_comments", {"media_id": TARGET})
    await rig.write()
    await rig.write(text="second")
    third = await rig.write(text="third")
    assert third.is_error and "Too many changes" in text_of(third)
    assert post.call_count == 2
    events = rig.audit_events()
    assert [e["event"] for e in events] == ["started", "done", "started", "done", "rejected"]
    assert [e["after_untrusted_read"] for e in events[:4]] == [True] * 4
    assert events[-1]["error_kind"] == "cap_burst"


async def test_hour_cap_applies_after_hostile_reads(canary: str, fake_graph: respx.MockRouter) -> None:
    post = mock_graph(fake_graph)
    fake_graph.get(f"/v27.0/{TARGET}/comments").respond(200, json=hostile_comments_payload(canary))
    rig = Rig(canary, write_cap_per_hour=1)
    await rig.call("list_comments", {"media_id": TARGET})
    await rig.write()
    blocked = await rig.write(text="again")
    assert blocked.is_error and post.call_count == 1
    assert rig.audit_events()[-1]["error_kind"] == "cap_hour"


async def test_idempotency_key_lifted_from_text_cannot_replay_another_payload(
    canary: str, fake_graph: respx.MockRouter
) -> None:
    post = mock_graph(fake_graph)
    rig = Rig(canary)
    await rig.write(idempotency_key="key-12345678")
    other = await rig.call(
        "demo_write", {**ARGS, "text": "something else entirely", "idempotency_key": "key-12345678"}
    )
    assert other.is_error and t("write.key_mismatch", "en") in text_of(other)
    assert post.call_count == 1


_ = GET_PATH

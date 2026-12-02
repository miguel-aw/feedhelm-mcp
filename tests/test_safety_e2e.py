"""The whole write pipeline over the real MCP protocol, with a demo write tool that lives in tests."""

import json
from typing import Any

import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import build_safety_context
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.tokens_issue import issue
from feedhelm_mcp.safety.wiring import build_guard
from feedhelm_mcp.tools.descriptions import APPROVAL_NOTICE, WRITE, WRITE_PROVENANCE_NOTICE
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeClock
from tests.fakes.demo_write import demo_write_specs
from tests.mcp_harness import call_tool, list_tools, result_json

TARGET = "17900000001"
GET_PATH = f"/v27.0/{TARGET}"
POST_PATH = f"/v27.0/{TARGET}/replies"
ARGS = {"target_id": TARGET, "text": "Thanks for reading"}


class Rig:
    def __init__(self, canary: str, **overrides: Any) -> None:
        self.canary = canary
        lang: Lang = overrides.pop("lang", "en")
        defaults: dict[str, Any] = {
            "ig_user_id": "1784000000",
            "write_capabilities": ["comments"],
            "write_min_interval_seconds": 0,
        }
        loaded = load_settings(overrides={**defaults, **overrides})
        self.settings = loaded.settings
        self.lang = lang
        self.redactor = Redactor()
        self.redactor.register(canary)
        clock = FakeClock()
        self.rt = ReadRuntime(
            self.settings,
            SecretStr(canary),
            self.redactor,
            lang,
            token_source="env",
            clock=clock.now,
            sleep=clock.sleep,
        )
        safety = build_safety_context(self.settings, self.redactor, SystemWallClock())
        guard = build_guard(
            self.settings, safety, reader_factory=self.rt.reader, writer_factory=self.rt.writer
        )
        specs = build_read_specs(
            self.rt, loaded, "0.1.0", extra=demo_write_specs(self.rt, guard), safety=safety
        )
        self.server = build_server(
            specs,
            self.redactor,
            "0.1.0",
            lifespan=self.rt.session,
            error_text=make_error_text(lang, self.settings.graph_host),
        )
        self.seen: list[str] = []

    async def call(self, name: str, args: dict[str, Any] | None = None) -> Any:
        result = await call_tool(self.server, name, args)
        self.seen.append(result_json(result))
        return result

    async def write(self, **extra: Any) -> Any:
        return await self.call("demo_write", {**ARGS, **extra})

    def token_for(self, pending_id: str) -> str:
        token = issue(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock(), pending_id, 600)
        self.seen.append("")  # issuing is the CLI's job; the token is checked against later output
        self.issued = token
        return token

    def audit_events(self) -> list[dict[str, Any]]:
        path = state_dir() / AUDIT_FILE_NAME
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]


def mock_graph(router: respx.MockRouter) -> respx.Route:
    router.get(GET_PATH).respond(200, json={"id": TARGET})
    return router.post(POST_PATH).respond(200, json={"id": "18000000999"})


def data(result: Any) -> dict[str, Any]:
    assert result.structured_content is not None
    return dict(result.structured_content)


def text_of(result: Any) -> str:
    return "".join(getattr(b, "text", "") for b in result.content)


async def test_capability_off_hides_the_demo_tool(canary: str) -> None:
    rig = Rig(canary, write_capabilities=[])
    assert "demo_write" not in {t_.name for t_ in await list_tools(rig.server)}
    result = await rig.write()
    assert result.is_error


async def test_capability_on_lists_it_with_write_annotations_and_notices(canary: str) -> None:
    rig = Rig(canary)
    tool = next(t_ for t_ in await list_tools(rig.server) if t_.name == "demo_write")
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is False and tool.annotations.idempotent_hint is False
    description = tool.description or ""
    assert WRITE in description and UNTRUSTED_NOTICE in description
    assert WRITE_PROVENANCE_NOTICE in description
    assert APPROVAL_NOTICE in description
    props = tool.input_schema["properties"]
    assert {"target_id", "text", "dry_run", "confirm_token", "idempotency_key"} <= set(props)


async def test_auto_posts_once_without_token_and_audits(canary: str, fake_graph: respx.MockRouter) -> None:
    post = mock_graph(fake_graph)
    rig = Rig(canary)
    result = await rig.write()
    assert not result.is_error
    assert data(result)["status"] == "done" and data(result)["result_id"] == "18000000999"
    assert post.call_count == 1
    audit = await rig.call("list_audit_log")
    blob = json.dumps(data(audit))
    assert '"started"' in blob and '"done"' in blob and "Thanks for reading" in blob
    assert [e["event"] for e in rig.audit_events()] == ["started", "done"]
    assert all(e["payload"]["text"] == "Thanks for reading" for e in rig.audit_events())


async def test_same_idempotency_key_posts_nothing_more(canary: str, fake_graph: respx.MockRouter) -> None:
    post = mock_graph(fake_graph)
    rig = Rig(canary)
    first = await rig.write(idempotency_key="key-12345678")
    second = await rig.write(idempotency_key="key-12345678")
    assert data(first)["status"] == "done" and data(second)["status"] == "duplicate"
    assert data(second)["result_id"] == "18000000999"
    assert post.call_count == 1


async def test_dry_run_in_auto_never_posts(canary: str, get_only_graph: respx.MockRouter) -> None:
    get_only_graph.get(GET_PATH).respond(200, json={"id": TARGET})
    rig = Rig(canary)
    result = await rig.write(dry_run=True)
    assert data(result)["status"] == "dry_run" and data(result)["preview"]["would_change"] is True
    assert [e["event"] for e in rig.audit_events()] == ["dry_run"]
    assert get_only_graph.forbidden_calls == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
async def test_confirm_flow_token_is_single_use_and_payload_bound(
    canary: str, fake_graph: respx.MockRouter, lang: Lang
) -> None:
    post = mock_graph(fake_graph)
    rig = Rig(canary, approval_mode="confirm", lang=lang, write_cap_per_hour=30, write_burst_max=50)
    pending = await rig.write()
    assert data(pending)["status"] == "approval_required" and post.call_count == 0
    pending_id = data(pending)["pending_id"]
    token = rig.token_for(pending_id)
    done = await rig.write(confirm_token=token)
    assert data(done)["status"] == "done" and post.call_count == 1
    reused = await rig.write(confirm_token=token)
    assert reused.is_error and t("write.token_used", lang) in text_of(reused)
    other = rig.token_for(data(await rig.write())["pending_id"])
    changed = await rig.call("demo_write", {**ARGS, "text": "A different message", "confirm_token": other})
    assert changed.is_error and t("write.token_changed", lang) in text_of(changed)
    assert post.call_count == 1


async def test_cap_rejection_is_plain_and_audited(canary: str, fake_graph: respx.MockRouter) -> None:
    post = mock_graph(fake_graph)
    rig = Rig(canary, write_cap_per_hour=1)
    await rig.write()
    second = await rig.call("demo_write", {**ARGS, "text": "Another one"})
    assert second.is_error and t("write.cap_reached", "en", minutes=0).split(" Try")[0] in text_of(second)
    assert post.call_count == 1
    events = rig.audit_events()
    assert events[-1]["event"] == "rejected" and events[-1]["error_kind"] == "cap_hour"


async def test_canaries_never_leave_the_server(canary: str, fake_graph: respx.MockRouter) -> None:
    mock_graph(fake_graph)
    rig = Rig(canary, approval_mode="confirm", write_cap_per_hour=30, write_burst_max=50)
    pending = await rig.write(text=f"{canary} please")
    token = rig.token_for(data(pending)["pending_id"])
    await rig.write(text=f"{canary} please", confirm_token=token)
    await rig.write(text=f"{canary} please", confirm_token=token)  # rejected: reused
    await rig.call("list_audit_log")
    audit_bytes = (state_dir() / AUDIT_FILE_NAME).read_bytes().decode()
    for blob in (*rig.seen, audit_bytes):
        assert canary not in blob
    assert all(token not in blob for blob in (*rig.seen, audit_bytes))
    assert (state_dir() / AUDIT_FILE_NAME).stat().st_mode & 0o077 == 0

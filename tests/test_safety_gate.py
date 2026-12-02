"""Capability gating: synthetic specs, then the real registry and MCP harness."""

import dataclasses
from typing import Any, get_args

import pytest
from pydantic import BaseModel, SecretStr

from feedhelm_mcp.config.settings import Settings, load_settings
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety import gate
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.shapes import Shape
from feedhelm_mcp.tools.spec import ToolSpec
from tests.fakes.clock import FakeClock
from tests.mcp_harness import call_tool, list_tools


class Out(BaseModel):
    ok: bool = True


async def _fn() -> Out:
    return Out()


def read(name: str = "r") -> ToolSpec:
    return ToolSpec(name, "R", describe("x"), _fn)


def write(name: str, capability: str) -> ToolSpec:
    return ToolSpec(
        name,
        "W",
        describe("x", write=True),
        _fn,
        read_only=False,
        destructive=True,
        idempotent=False,
        untrusted_output=True,
        capability=capability,  # type: ignore[arg-type]
    )


def test_enabled_capabilities_from_settings() -> None:
    assert gate.enabled_capabilities(Settings()) == frozenset()
    assert gate.enabled_capabilities(Settings(write_capabilities=["comments", "publish"])) == {
        "comments",
        "publish",
    }


def test_filter_empty_keeps_only_reads() -> None:
    specs = [read("a"), write("w1", "comments"), read("b")]
    assert [s.name for s in gate.filter_specs(specs, frozenset())] == ["a", "b"]


def test_filter_keeps_enabled_capability_and_order() -> None:
    specs = [write("w1", "comments"), read("a"), write("w2", "publish"), write("w3", "comments")]
    assert [s.name for s in gate.filter_specs(specs, frozenset({"comments"}))] == ["w1", "a", "w3"]


def test_filter_drops_unknown_capability() -> None:
    assert gate.filter_specs([write("w", "nonsense")], frozenset({"comments"})) == []


def test_write_with_no_capability_never_passes() -> None:
    spec = dataclasses.replace(write("w", "comments"), capability=None)
    assert gate.filter_specs([spec], frozenset({"comments"})) == []


def test_assert_no_leaked_writes() -> None:
    gate.assert_no_leaked_writes([read(), write("ok", "comments")], frozenset({"comments"}))
    with pytest.raises(ValueError, match="leaky"):
        gate.assert_no_leaked_writes([write("leaky", "publish")], frozenset({"comments"}))


def test_capability_enabled_and_require() -> None:
    assert gate.capability_enabled(Settings(write_capabilities=["comments"]), "comments") is True
    assert gate.capability_enabled(Settings(), "comments") is False
    with pytest.raises(SafetyProblem) as info:
        gate.require_capability(Settings(), "comments")
    assert info.value.key == "write.not_enabled"
    gate.require_capability(Settings(write_capabilities=["comments"]), "comments")


# ---- real registry and MCP protocol ----


def _rt(capabilities: list[str]) -> tuple[ReadRuntime, Any, Redactor]:
    loaded = load_settings(overrides={"ig_user_id": "1784000000", "write_capabilities": capabilities})
    redactor = Redactor()
    clock = FakeClock()
    rt = ReadRuntime(
        loaded.settings,
        SecretStr("x" * 20),
        redactor,
        "en",
        token_source="env",
        clock=clock.now,
        sleep=clock.sleep,
    )
    return rt, loaded, redactor


def _server(rt: ReadRuntime, loaded: Any, redactor: Redactor, extra: list[ToolSpec]) -> Any:
    return build_server(
        build_read_specs(rt, loaded, "0.1.0", extra=extra),
        redactor,
        "0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


async def test_default_listing_has_no_write_tool() -> None:
    rt, loaded, redactor = _rt([])
    server = _server(rt, loaded, redactor, [write("demo_comment", "comments")])
    tools = await list_tools(server)
    assert "demo_comment" not in {t.name for t in tools}
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


async def test_enabling_a_capability_registers_only_its_tools_and_hidden_ones_cannot_be_called() -> None:
    rt, loaded, redactor = _rt(["comments"])
    extra = [write("demo_comment", "comments"), write("demo_publish", "publish")]
    server = _server(rt, loaded, redactor, extra)
    names = {t.name for t in await list_tools(server)}
    assert "demo_comment" in names and "demo_publish" not in names
    result = await call_tool(server, "demo_publish", {})
    assert result.is_error


def test_leaked_spec_trips_the_assertion(monkeypatch: pytest.MonkeyPatch) -> None:
    rt, loaded, _redactor = _rt([])
    monkeypatch.setattr("feedhelm_mcp.tools.registry.filter_specs", lambda specs, enabled: list(specs))
    with pytest.raises(ValueError, match="disabled capability"):
        build_read_specs(rt, loaded, "0.1.0", extra=[write("demo_comment", "comments")])


def test_extra_specs_stay_last_and_are_label_checked() -> None:
    rt, loaded, _ = _rt(["comments"])
    specs = build_read_specs(rt, loaded, "0.1.0", extra=[write("zz", "comments")])
    assert specs[0].name == "server_status" and specs[-1].name == "zz"
    bad = dataclasses.replace(write("bad", "comments"), description="Write. nothing else")
    with pytest.raises(ValueError, match="bad"):
        build_read_specs(rt, loaded, "0.1.0", extra=[bad])


async def test_call_time_recheck_raises_a_safety_problem() -> None:
    settings = Settings(write_capabilities=["comments"])

    async def guarded() -> Out:
        gate.require_capability(Settings(), "comments")  # settings changed after registration
        return Out()

    spec = dataclasses.replace(write("demo_comment", "comments"), fn=guarded)
    rt, loaded, redactor = _rt(["comments"])
    del settings
    server = _server(rt, loaded, redactor, [spec])
    result = await call_tool(server, "demo_comment", {})
    assert result.is_error
    text = "".join(getattr(b, "text", "") for b in result.content)
    assert "write.not_enabled" not in text and text.strip()


# ---- plan 10: shared inputs, guard wiring and the production surface ----


def test_shared_write_inputs_show_in_the_schema() -> None:
    from pydantic import TypeAdapter

    from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey

    async def tool(
        dry_run: DryRun = False, confirm_token: ConfirmToken = None, idempotency_key: IdemKey = None
    ) -> Out:
        return Out()

    props = TypeAdapter(tool).json_schema()["properties"]
    assert set(props) == {"dry_run", "confirm_token", "idempotency_key"}
    assert props["dry_run"]["default"] is False
    assert "maxLength" in str(props["idempotency_key"]) and "maxLength" in str(props["confirm_token"])
    ConfirmTokenAdapter = TypeAdapter(ConfirmToken)
    assert ConfirmTokenAdapter.validate_python(None) is None
    # The schema only bounds the length; the strict shape is checked in feedhelm (tools/shapes.py).
    token_shape = next(m for m in get_args(ConfirmToken) if isinstance(m, Shape))
    for bad in ("x" * 65, "has space", "a/b", ""):
        assert not token_shape.accepts(bad)
    assert token_shape.accepts("abc_DEF-123")
    key_shape = next(m for m in get_args(IdemKey) if isinstance(m, Shape))
    for bad in ("short", "a" * 65, "bad key!!"):
        assert not key_shape.accepts(bad)
    assert key_shape.accepts("request-0001")
    for too_long in ("x" * 300,):
        with pytest.raises(ValueError):
            ConfirmTokenAdapter.validate_python(too_long)
        with pytest.raises(ValueError):
            TypeAdapter(IdemKey).validate_python(too_long)


async def test_build_guard_is_lazy_and_shares_the_taint_clock(tmp_path: Any) -> None:
    from feedhelm_mcp.safety.clock import SystemWallClock
    from feedhelm_mcp.safety.context import build_safety_context
    from feedhelm_mcp.safety.wiring import build_guard

    rt, loaded, redactor = _rt(["comments"])
    safety = build_safety_context(loaded.settings, redactor, SystemWallClock())
    guard = build_guard(loaded.settings, safety, reader_factory=rt.reader, writer_factory=rt.writer)
    assert not list(safety.state_dir.rglob("*")) if safety.state_dir.exists() else True
    assert guard.taint is safety.taint


def test_build_write_specs_is_empty_in_phase_5() -> None:
    from feedhelm_mcp.tools.writes import build_write_specs

    rt, loaded, _ = _rt(["comments", "publish"])
    assert build_write_specs(rt, None, loaded.settings) == []


def test_production_listing_with_every_capability_has_no_write_or_demo_tool() -> None:
    from feedhelm_mcp.config.capabilities import WRITE_CAPABILITIES

    rt, loaded, _ = _rt(list(WRITE_CAPABILITIES))
    specs = build_read_specs(rt, loaded, "0.1.0")
    assert all(s.read_only for s in specs)
    assert not [s.name for s in specs if s.name.startswith("demo_")]


def test_demo_write_is_not_referenced_under_src() -> None:
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src"
    assert [p.name for p in src.rglob("*.py") if "demo_write" in p.read_text()] == []


def read_needing(name: str, capability: str) -> ToolSpec:
    return dataclasses.replace(read(name), requires_capability=capability)  # type: ignore[arg-type]


def test_filter_drops_read_whose_required_capability_is_off() -> None:
    specs = [read("a"), read_needing("dm", "messages"), write("w", "comments")]
    assert [s.name for s in gate.filter_specs(specs, frozenset())] == ["a"]
    assert [s.name for s in gate.filter_specs(specs, frozenset({"comments"}))] == ["a", "w"]
    assert [s.name for s in gate.filter_specs(specs, frozenset({"messages"}))] == ["a", "dm"]


def test_assert_no_leaked_raises_for_disabled_read_capability() -> None:
    with pytest.raises(ValueError):
        gate.assert_no_leaked_writes([read_needing("dm", "messages")], frozenset({"comments"}))
    gate.assert_no_leaked_writes([read_needing("dm", "messages")], frozenset({"messages"}))


def test_label_problems_reject_requires_capability_on_a_write() -> None:
    from feedhelm_mcp.tools.descriptions import label_problems

    bad = dataclasses.replace(write("w", "comments"), requires_capability="messages")
    assert any("requires_capability" in p for p in label_problems(bad))
    assert label_problems(read_needing("dm", "messages")) == []

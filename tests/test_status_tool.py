"""server_status is an SDK-free tool: pure data, no token value anywhere."""

import dataclasses

import pytest

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.status import ServerStatus, status_specs


def _spec(source: str | None = "env") -> ToolSpec:
    specs = status_specs(load_settings(), token_source=source, version="0.1.0")
    assert len(specs) == 1
    return specs[0]


def test_toolspec_is_frozen_with_defaults() -> None:
    async def fn() -> ServerStatus:
        raise NotImplementedError

    spec = ToolSpec(name="x", title="X", description="d", fn=fn)
    assert (spec.read_only, spec.destructive, spec.idempotent, spec.open_world) == (True, False, True, True)
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.name = "y"  # type: ignore[misc]


def test_status_spec_metadata() -> None:
    spec = _spec()
    assert spec.name == "server_status"
    assert (spec.read_only, spec.destructive, spec.idempotent, spec.open_world) == (True, False, True, False)
    assert spec.description.startswith("Read-only.")
    assert "never shown" in spec.description


async def test_status_default_result() -> None:
    result = await _spec().fn()
    assert result == ServerStatus(
        name="feedhelm",
        version="0.1.0",
        graph_version="v27.0",
        graph_host="graph.facebook.com",
        approval_mode="auto",
        token_configured=True,
        token_source="env",
        writes_enabled=False,
        write_capabilities=[],
        settings_sources=None,
    )


async def test_status_without_token() -> None:
    result = await _spec(source=None).fn()
    assert result.token_configured is False
    assert result.token_source is None


async def test_status_verbose_has_sources_only() -> None:
    result = await _spec().fn(verbose=True)
    sources = result.settings_sources
    assert sources is not None
    assert sources["graph_version"] == "default"
    assert sources["config_file_found"] is False
    assert sources["env_file_found"] is False
    dumped = result.model_dump_json()
    assert "graph.facebook.com" in dumped  # top-level field, fine
    assert "/" not in str(sources)  # no file paths


def test_status_model_has_no_secret_field() -> None:
    names = set(ServerStatus.model_fields)
    assert {"token_configured", "token_source"} <= names
    assert not [n for n in names if "secret" in n or n in {"token", "access_token", "token_value"}]
    assert ServerStatus.model_config.get("extra") == "forbid"


async def test_status_reports_real_write_state() -> None:
    loaded = load_settings(
        overrides={"write_capabilities": ["comments", "publish"], "approval_mode": "confirm"}
    )
    (spec,) = status_specs(loaded, "env", "0.1.0")
    result = await spec.fn()
    assert result.writes_enabled is True
    assert result.write_capabilities == ["comments", "publish"]
    assert result.approval_mode == "confirm"
    assert "restart" in spec.description.lower()


# --- the scheduled-post helper line (Phase 8) ---


class _Line:
    def __init__(self, text: str = "The scheduled-post helper is running.") -> None:
        self.text = text
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        return self.text


def _scheduled_spec(capabilities: list[str], line: _Line | None) -> ToolSpec:
    loaded = load_settings(overrides={"write_capabilities": capabilities})
    return status_specs(loaded, token_source="env", version="0.1.0", scheduler_line=line)[0]


async def test_status_has_one_scheduler_line_when_publish_is_on() -> None:
    line = _Line()
    result = await _scheduled_spec(["publish"], line).fn()
    assert result.scheduler == "The scheduled-post helper is running."
    assert line.calls == 1


async def test_status_never_asks_about_the_helper_when_publish_is_off() -> None:
    line = _Line()
    result = await _scheduled_spec(["comments"], line).fn()
    assert result.scheduler is None and line.calls == 0


async def test_status_without_a_scheduler_probe_has_no_line() -> None:
    result = await _scheduled_spec(["publish"], None).fn()
    assert result.scheduler is None

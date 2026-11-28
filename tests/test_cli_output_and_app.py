"""emit() scrubs everything it prints; run_serve wires the server in the safe order."""

import logging
from pathlib import Path
from typing import Any

import pytest

from feedhelm_mcp import app
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.config.settings import ConfigError, LoadedSettings, load_settings
from feedhelm_mcp.credentials.provider import TokenLookup
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools import registry
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.spec import ToolSpec


def test_emit_scrubs_stdout(capsys: pytest.CaptureFixture[str], canary: str) -> None:
    redactor = Redactor()
    redactor.register(canary)
    emit(f"hello {canary}", redactor)
    captured = capsys.readouterr()
    assert captured.out == "hello [REDACTED]\n"
    assert captured.err == ""


def test_emit_err_goes_to_stderr(capsys: pytest.CaptureFixture[str], canary: str) -> None:
    redactor = Redactor()
    redactor.register(canary)
    emit(f"bad {canary}", redactor, err=True)
    captured = capsys.readouterr()
    assert captured.err == "bad [REDACTED]\n"
    assert captured.out == ""


def test_emit_flushes_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    flushes: list[bool] = []

    class Stream:
        def write(self, text: str) -> int:
            return len(text)

        def flush(self) -> None:
            flushes.append(True)

    monkeypatch.setattr("sys.stdout", Stream())
    emit("x", Redactor())
    assert flushes


class Recorder:
    """Replaces the collaborators of app.run_serve and records the call order."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, token: str | None, canary: str
    ) -> None:
        self.calls: list[str] = []
        self.status_args: tuple[Any, ...] = ()
        self.build_args: tuple[Any, ...] = ()
        self.log_levels: list[str] = []
        self.token = token
        self.canary = canary
        self.load_error: Exception | None = None
        real_status = registry.status_specs

        def fake_setup_logging(
            redactor: Redactor, *, level: str = "INFO", stream: Any = None
        ) -> logging.Handler:
            self.calls.append("setup_logging")
            self.log_levels.append(level)
            return logging.NullHandler()

        def fake_load_settings(**kwargs: Any) -> LoadedSettings:
            self.calls.append("load_settings")
            if self.load_error is not None:
                raise self.load_error
            return load_settings(
                config_file=tmp_path / "none.toml", env_file=None, overrides={"log_level": "WARNING"}
            )

        recorder = self

        class FakeProvider:
            def __init__(self, redactor: Redactor, **kwargs: Any) -> None:
                self.redactor = redactor

            def get_token(self) -> TokenLookup | None:
                recorder.calls.append("get_token")
                if recorder.token is None:
                    return None
                self.redactor.register(recorder.token)
                return TokenLookup(value=recorder.token, source="env")  # type: ignore[arg-type]

        def fake_status(
            loaded: LoadedSettings, token_source: str | None, version: str, **kwargs: Any
        ) -> list[ToolSpec]:
            self.calls.append("status_specs")
            self.status_args = (token_source, version)
            return real_status(loaded, token_source, version, **kwargs)

        def fake_build(specs: Any, redactor: Redactor, version: str, **kwargs: Any) -> object:
            self.calls.append("build_server")
            self.build_args = (list(specs), redactor, version)
            return object()

        def fake_run(server: object) -> None:
            self.calls.append("run_stdio")

        monkeypatch.setattr(app, "setup_logging", fake_setup_logging)
        monkeypatch.setattr(app, "load_settings", fake_load_settings)
        monkeypatch.setattr(app, "CredentialProvider", FakeProvider)
        monkeypatch.setattr(registry, "status_specs", fake_status)
        monkeypatch.setattr(app, "build_server", fake_build)
        monkeypatch.setattr(app, "run_stdio", fake_run)


def _dedupe(calls: list[str]) -> list[str]:
    seen: list[str] = []
    for call in calls:
        if call not in seen:
            seen.append(call)
    return seen


def test_run_serve_order(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=canary, canary=canary)
    assert app.run_serve(Redactor()) == 0
    assert _dedupe(rec.calls) == [
        "setup_logging",
        "load_settings",
        "get_token",
        "status_specs",
        "build_server",
        "run_stdio",
    ]
    assert rec.calls[0] == "setup_logging"
    assert rec.calls.index("build_server") > rec.calls.index("get_token")


def test_run_serve_reapplies_logging_with_settings_level(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str
) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=canary, canary=canary)
    app.run_serve(Redactor())
    assert rec.log_levels[-1] == "WARNING"
    assert rec.calls.index("setup_logging", 1) < rec.calls.index("get_token")


def test_run_serve_passes_source_not_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str
) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=canary, canary=canary)
    app.run_serve(Redactor())
    assert rec.status_args[0] == "env"
    assert canary not in repr(rec.status_args)
    assert canary not in repr(rec.build_args[0])
    assert canary not in repr(rec.build_args[2])


def test_run_serve_without_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=None, canary=canary)
    assert app.run_serve(Redactor()) == 0
    assert rec.status_args[0] is None


def test_run_serve_forwards_extra_specs_after_status(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str
) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=None, canary=canary)

    async def extra() -> Any:
        return None

    spec = ToolSpec(name="extra", title="Extra", description=describe("x"), fn=extra)
    app.run_serve(Redactor(), extra_specs=[spec])
    specs = rec.build_args[0]
    assert specs[-1] is spec
    assert specs[0].name == "server_status"


def _write_spec(name: str, capability: str, description: str | None = None) -> ToolSpec:
    async def fn() -> Any:
        return None

    return ToolSpec(
        name=name,
        title="W",
        description=description or describe("w", write=True),
        fn=fn,
        read_only=False,
        destructive=True,
        idempotent=False,
        untrusted_output=True,
        capability=capability,  # type: ignore[arg-type]
    )


def test_run_serve_extra_write_spec_of_disabled_capability_never_reaches_the_sdk(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str
) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=None, canary=canary)
    app.run_serve(Redactor(), extra_specs=[_write_spec("hidden_write", "comments")])
    assert "hidden_write" not in [s.name for s in rec.build_args[0]]


def test_run_serve_bad_label_on_extra_spec_fails_before_the_server_is_built(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str
) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=None, canary=canary)
    with pytest.raises(ValueError, match="bad"):
        app.run_serve(
            Redactor(), extra_specs=[_write_spec("bad", "comments", description="Write. no notice")]
        )
    assert "build_server" not in rec.calls


def test_run_serve_config_error_returns_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, canary: str, caplog: pytest.LogCaptureFixture
) -> None:
    rec = Recorder(monkeypatch, tmp_path, token=canary, canary=canary)
    rec.load_error = ConfigError("invalid settings (graph_version: bad)")
    with caplog.at_level(logging.ERROR):
        assert app.run_serve(Redactor()) == 2
    assert "build_server" not in rec.calls
    assert "run_stdio" not in rec.calls
    assert "invalid settings" in caplog.text

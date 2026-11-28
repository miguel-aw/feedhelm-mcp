"""One canary assertion per output boundary, with registration done the production way."""

import asyncio
import getpass
import io
import logging
import re
import sys
import warnings
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import respx
from mcp import Client
from pydantic import BaseModel

from feedhelm_mcp.cli.main import main, make_excepthook
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.config.settings import LoadedSettings, load_settings
from feedhelm_mcp.credentials.provider import ACCESS_TOKEN_ENV, CredentialProvider, TokenLookup
from feedhelm_mcp.mcp_server import build_server
from feedhelm_mcp.redact.logging import setup_logging
from feedhelm_mcp.redact.redactor import REDACTED, Redactor
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.status import status_specs
from tests.fakes.clock import FakeClock
from tests.fakes.graph_fixtures import (
    debug_token_payload,
    error_body,
    ig_account_payload,
    publishing_limit_payload,
)


class Echo(BaseModel):
    note: str


class Wired:
    """Settings, provider and redactor wired as run_serve wires them."""

    def __init__(self, loaded: LoadedSettings, lookup: TokenLookup, redactor: Redactor) -> None:
        self.loaded = loaded
        self.lookup = lookup
        self.redactor = redactor


def _wire(env_file: Path | None = None) -> Wired:
    redactor = Redactor()
    loaded = load_settings(env_file=env_file)
    lookup = CredentialProvider(redactor, env_file=loaded.env_file).get_token()
    assert lookup is not None
    return Wired(loaded, lookup, redactor)


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, canary: str) -> Wired:
    monkeypatch.setenv(ACCESS_TOKEN_ENV, canary)
    return _wire()


@pytest.fixture(autouse=True)
def _restore_globals() -> Iterator[None]:
    root = logging.getLogger()
    saved_handlers, saved_level, saved_hook = list(root.handlers), root.level, sys.excepthook
    try:
        yield
    finally:
        sys.excepthook = saved_hook
        logging.captureWarnings(False)
        for handler in list(root.handlers):
            root.removeHandler(handler)
        for handler in saved_handlers:
            root.addHandler(handler)
        root.setLevel(saved_level)


@pytest.fixture
def log_stream() -> io.StringIO:
    return io.StringIO()


def _server(wired: Wired, canary: str) -> Any:
    async def leak() -> Echo:
        return Echo(note=f"value {canary} here")

    async def boom() -> Echo:
        raise ValueError(f"upstream said {canary}")

    specs = [
        *status_specs(wired.loaded, wired.lookup.source, "0.1.0"),
        ToolSpec(name="leak", title="Leak", description="Read-only. test", fn=leak),
        ToolSpec(name="boom", title="Boom", description="Read-only. test", fn=boom),
    ]
    return build_server(specs, wired.redactor, "0.1.0")


async def test_boundary_1_tool_result(wired: Wired, canary: str) -> None:
    async with Client(_server(wired, canary)) as client:
        result = await client.call_tool("leak", {})
    text = result.model_dump_json()
    assert REDACTED in text
    assert canary not in text


async def test_boundary_2_tool_error(wired: Wired, canary: str) -> None:
    async with Client(_server(wired, canary)) as client:
        result = await client.call_tool("boom", {})
    text = result.model_dump_json()
    assert result.is_error
    assert REDACTED in text
    assert canary not in text


async def test_boundary_3_validation_echo(wired: Wired, canary: str) -> None:
    async with Client(_server(wired, canary)) as client:
        try:
            text = (await client.call_tool("server_status", {"verbose": canary})).model_dump_json()
        except Exception as exc:  # the SDK may raise instead of returning an error result
            text = repr(exc) + str(exc)
    assert canary not in text


def test_boundary_4_cli_stdout_and_stderr(
    wired: Wired, canary: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["version"]) == 0
    emit(f"out {canary}", wired.redactor)
    emit(f"err {canary}", wired.redactor, err=True)
    captured = capsys.readouterr()
    assert "feedhelm" in captured.out
    assert REDACTED in captured.out
    assert REDACTED in captured.err
    assert canary not in captured.out + captured.err


def test_boundary_5_log_traceback(wired: Wired, canary: str, log_stream: io.StringIO) -> None:
    setup_logging(wired.redactor, stream=log_stream)
    try:
        raise ValueError(f"upstream said {canary}")
    except ValueError:
        logging.getLogger("boundary").exception("failed for %s", canary)
    text = log_stream.getvalue()
    assert "ValueError" in text
    assert REDACTED in text
    assert canary not in text


def test_boundary_6_httpx_logger(wired: Wired, canary: str, log_stream: io.StringIO) -> None:
    setup_logging(wired.redactor, stream=log_stream)
    logging.getLogger("httpx").warning(
        'HTTP Request: GET https://graph.example/me?fields=id&x=%s "200"', canary
    )
    text = log_stream.getvalue()
    assert REDACTED in text
    assert canary not in text


def test_boundary_7_warnings(wired: Wired, canary: str, log_stream: io.StringIO) -> None:
    setup_logging(wired.redactor, stream=log_stream)
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.warn(f"careful {canary}", UserWarning, stacklevel=1)
    text = log_stream.getvalue()
    assert "careful" in text
    assert canary not in text


def test_boundary_8_excepthook(
    wired: Wired, canary: str, log_stream: io.StringIO, capsys: pytest.CaptureFixture[str]
) -> None:
    setup_logging(wired.redactor, stream=log_stream)
    hook = make_excepthook(wired.redactor)
    try:
        raise RuntimeError(f"fatal {canary}")
    except RuntimeError:
        hook(*sys.exc_info())  # type: ignore[arg-type]
    captured = capsys.readouterr()
    assert REDACTED in captured.err
    assert canary not in captured.out + captured.err + log_stream.getvalue()


def test_boundary_9_reprs(wired: Wired, canary: str) -> None:
    blob = repr(wired.lookup) + str(wired.lookup) + repr(wired.loaded) + str(wired.loaded)
    assert canary not in blob


async def test_boundary_10_dotenv_source(
    monkeypatch: pytest.MonkeyPatch, canary: str, tmp_path: Path
) -> None:
    monkeypatch.delenv(ACCESS_TOKEN_ENV, raising=False)
    env_file = tmp_path / "token.env"
    env_file.write_text(f"{ACCESS_TOKEN_ENV}={canary}\n")
    wired = _wire(env_file)
    assert wired.lookup.source == "dotenv"
    async with Client(_server(wired, canary)) as client:
        leaked = (await client.call_tool("leak", {})).model_dump_json()
        status = await client.call_tool("server_status", {})
    assert REDACTED in leaked
    assert canary not in leaked
    assert status.structured_content is not None
    assert status.structured_content["token_source"] == "dotenv"
    assert canary not in status.model_dump_json()


async def test_boundary_11_keyring_source(monkeypatch: pytest.MonkeyPatch, canary: str) -> None:
    import keyring

    from feedhelm_mcp.credentials.provider import KEYRING_SERVICE, KEYRING_USERNAME

    monkeypatch.delenv(ACCESS_TOKEN_ENV, raising=False)
    keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, canary)  # in-memory backend from conftest
    wired = _wire()
    assert wired.lookup.source == "keyring"
    async with Client(_server(wired, canary)) as client:
        leaked = (await client.call_tool("leak", {})).model_dump_json()
        status = await client.call_tool("server_status", {})
    assert REDACTED in leaked
    assert canary not in leaked + status.model_dump_json()
    assert status.structured_content is not None
    assert status.structured_content["token_source"] == "keyring"


# --- Phase 2 command boundaries (12-16): both secrets, end to end, fake Graph ---

APP_ID = "1234567890"
IG_ID = "1784000000"
ALL_SCOPES = (
    "instagram_basic",
    "pages_read_engagement",
    "pages_show_list",
    "instagram_content_publish",
    "instagram_manage_comments",
    "instagram_manage_insights",
)


@pytest.fixture
def cli_runtime(monkeypatch: pytest.MonkeyPatch, fake_clock: FakeClock, tmp_path: Path) -> Path:
    """No real sleeps, fixed clock; returns a private env file with the non-secret settings."""
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.CLOCK", fake_clock.now)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.SLEEP", fake_clock.sleep)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.NOW", lambda: datetime(2026, 11, 20, 12, 0, tzinfo=UTC))
    env_file = tmp_path / "phase2.env"
    env_file.write_text(f"FEEDHELM_APP_ID={APP_ID}\nFEEDHELM_IG_USER_ID={IG_ID}\n", encoding="utf-8")
    return env_file


def _both_in_env(monkeypatch: pytest.MonkeyPatch, token: str, secret: str) -> None:
    monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", token)
    monkeypatch.setenv("FEEDHELM_APP_SECRET", secret)


def _echo(token: str, secret: str) -> str:
    return f"bad {token} and {secret} and {token}|{secret} input_token={token}"


def _assert_clean(capsys: pytest.CaptureFixture[str], *secrets: str) -> str:
    out, err = capsys.readouterr()
    everything = out + err
    for secret in secrets:
        assert secret not in everything
    return everything


def test_boundary_12_verify_error_echo(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _both_in_env(monkeypatch, canary, meta_like_canary)
    fake_graph.get("/v27.0/debug_token").respond(
        400, json=error_body(190, 463, message=_echo(canary, meta_like_canary))
    )
    assert main(["verify", "--env-file", str(cli_runtime), "--lang", "en"]) == 1
    text = _assert_clean(capsys, canary, meta_like_canary)
    assert "Details for support" in text


def test_boundary_13_doctor_error_echo(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _both_in_env(monkeypatch, canary, meta_like_canary)
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=ALL_SCOPES))
    fake_graph.get(f"/v27.0/{IG_ID}").respond(
        400, json=error_body(4, message=_echo(canary, meta_like_canary))
    )
    fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(200, json=publishing_limit_payload(1))
    assert main(["doctor", "--env-file", str(cli_runtime), "--lang", "en"]) == 1
    text = _assert_clean(capsys, canary, meta_like_canary)
    assert "[PROBLEM]" in text


def test_boundary_14_credentials_set(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    meta_like_canary: str,
) -> None:
    import keyring

    class Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", Tty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": meta_like_canary)
    assert main(["credentials", "set", "token", "--env-file", str(tmp_path / ".env"), "--lang", "en"]) == 0
    assert keyring.get_password("feedhelm", "access_token") == meta_like_canary
    text = _assert_clean(capsys, meta_like_canary)
    assert "Saved" in text


def test_boundary_15_debug_token_debug_logs(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _both_in_env(monkeypatch, canary, meta_like_canary)
    monkeypatch.setenv("FEEDHELM_LOG_LEVEL", "DEBUG")
    # Let the HTTP client libraries log at DEBUG too (production keeps them quiet).
    monkeypatch.setattr("feedhelm_mcp.redact.logging.QUIET_LOGGERS", ())
    for name in ("httpx", "httpcore"):
        monkeypatch.setattr(logging.getLogger(name), "level", logging.NOTSET)
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=ALL_SCOPES))
    fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    assert main(["verify", "--env-file", str(cli_runtime), "--lang", "en"]) == 0
    text = _assert_clean(capsys, canary, meta_like_canary, f"{APP_ID}|{meta_like_canary}")
    assert "debug_token" in text, (
        "the HTTP client must have logged the request for this test to mean anything"
    )
    assert f"input_token={canary}" not in text


def test_boundary_16_keychain_sources_doctor(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    import keyring

    keyring.set_password("feedhelm", "access_token", meta_like_canary)
    keyring.set_password("feedhelm", "app_secret", canary)
    fake_graph.get("/v27.0/debug_token").respond(
        400, json=error_body(190, 463, message=_echo(meta_like_canary, canary))
    )
    assert main(["doctor", "--env-file", str(cli_runtime), "--lang", "en"]) == 1
    text = _assert_clean(capsys, canary, meta_like_canary)
    assert "system keychain" in text


# ---- boundaries 17+: the read tools (03-10) ----

from feedhelm_mcp.tools.registry import build_read_specs  # noqa: E402
from feedhelm_mcp.tools.runtime import ReadRuntime  # noqa: E402
from tests.fakes.graph_fixtures import (  # noqa: E402
    comment_payload,
    comments_page_payload,
    media_item_payload,
    media_page_payload,
    replies_payload,
)
from tests.mcp_harness import call_tool, result_json  # noqa: E402

_MEDIA = "/v27.0/17900000001"
_IGP = "/v27.0/1784000000"
_ERROR_CALLS: list[tuple[str, dict[str, Any], str]] = [
    ("verify_account", {}, _IGP),
    ("get_publishing_quota", {}, f"{_IGP}/content_publishing_limit"),
    ("list_media", {}, f"{_IGP}/media"),
    ("get_media", {"media_id": "17900000001"}, _MEDIA),
    ("get_container_status", {"container_id": "17900000001"}, _MEDIA),
    ("get_media_insights", {"media_id": "17900000001", "product_type": "FEED"}, f"{_MEDIA}/insights"),
    ("get_account_insights", {}, f"{_IGP}/insights"),
    ("list_comments", {"media_id": "17900000001"}, f"{_MEDIA}/comments"),
    ("list_comment_replies", {"comment_id": "17900000001"}, f"{_MEDIA}/replies"),
]


def _read_server(rt: ReadRuntime, redactor: Redactor) -> Any:
    from feedhelm_mcp.tools.errors import make_error_text

    return build_server(
        list(build_read_specs(rt, load_settings(), "0.1.0")),
        redactor,
        version="0.1.0",
        lifespan=rt.session,
        error_text=make_error_text(rt.lang, rt.settings.graph_host),
    )


async def test_boundary_17_caption_through_media_tools(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    item = media_item_payload(caption=f"my key {meta_like_canary}", alt_text=f"alt {meta_like_canary}")
    fake_graph.get(f"{_IGP}/media").respond(200, json=media_page_payload([item]))
    fake_graph.get(_MEDIA).respond(200, json=item)
    server = _read_server(read_runtime, graph_redactor)
    for name, args in (("list_media", {}), ("get_media", {"media_id": "17900000001"})):
        text = result_json(await call_tool(server, name, args))
        assert meta_like_canary not in text, name
        assert REDACTED in text, name


async def test_boundary_18_comment_text_and_username(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    row = comment_payload(text=f"token {meta_like_canary}", username=f"user_{meta_like_canary}")
    fake_graph.get(f"{_MEDIA}/comments").respond(200, json=comments_page_payload([row]))
    fake_graph.get(f"{_MEDIA}/replies").respond(200, json=replies_payload([row]))
    server = _read_server(read_runtime, graph_redactor)
    calls = (
        ("list_comments", {"media_id": "17900000001"}),
        ("list_comment_replies", {"comment_id": "17900000001"}),
    )
    for name, args in calls:
        text = result_json(await call_tool(server, name, args))
        assert meta_like_canary not in text, name
        assert REDACTED in text, name


@pytest.mark.parametrize(("name", "args", "path"), _ERROR_CALLS, ids=[c[0] for c in _ERROR_CALLS])
async def test_boundary_19_meta_error_echo(
    read_runtime: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    meta_like_canary: str,
    name: str,
    args: dict[str, Any],
    path: str,
) -> None:
    message = f"Invalid token {meta_like_canary} supplied"
    fake_graph.get(path).respond(400, json=error_body(100, message=message))
    result = await call_tool(_read_server(read_runtime, graph_redactor), name, args)
    text = result_json(result)
    if name == "verify_account":  # reports the failure as data, not as an MCP error
        assert result.structured_content is not None
        assert result.structured_content["ok"] is False
    else:
        assert result.is_error
        assert "Details for support" in text
    assert meta_like_canary not in text
    assert "Invalid token" not in text  # Meta's own message is never shown


async def test_boundary_20_validation_echo(
    read_runtime: ReadRuntime, fake_graph: respx.MockRouter, graph_redactor: Redactor, meta_like_canary: str
) -> None:
    server = _read_server(read_runtime, graph_redactor)
    cases = (
        ("list_media", {"after": meta_like_canary + "!"}),
        ("get_media", {"media_id": meta_like_canary}),
        ("get_container_status", {"container_id": meta_like_canary}),
        ("get_media_insights", {"media_id": meta_like_canary}),
        ("get_media_insights", {"media_id": "1", "metrics": [meta_like_canary]}),
        ("get_account_insights", {"metrics": [meta_like_canary]}),
        ("get_account_insights", {"breakdown": meta_like_canary}),
        ("list_comments", {"media_id": meta_like_canary}),
        ("list_comments", {"media_id": "1", "after": meta_like_canary + "!"}),
        ("list_comment_replies", {"comment_id": meta_like_canary}),
        ("server_status", {"verbose": meta_like_canary}),
    )
    for name, args in cases:
        try:
            text = result_json(await call_tool(server, name, args))
        except Exception as exc:  # the SDK may raise instead of returning an error result
            text = repr(exc) + str(exc)
        assert meta_like_canary not in text, (name, args)
    assert len(fake_graph.calls) == 0


async def test_boundary_21_debug_logs_have_no_bodies(
    read_runtime: ReadRuntime,
    fake_graph: respx.MockRouter,
    graph_redactor: Redactor,
    meta_like_canary: str,
    log_stream: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("feedhelm_mcp.redact.logging.QUIET_LOGGERS", ())
    for logger_name in ("httpx", "httpcore"):
        monkeypatch.setattr(logging.getLogger(logger_name), "level", logging.NOTSET)
    setup_logging(graph_redactor, level="DEBUG", stream=log_stream)
    caption = f"PRIVATE-CAPTION-BODY {meta_like_canary}"
    fake_graph.get(f"{_IGP}/media").respond(
        200, json=media_page_payload([media_item_payload(caption=caption)])
    )
    await call_tool(_read_server(read_runtime, graph_redactor), "list_media")
    text = log_stream.getvalue()
    assert meta_like_canary not in text
    assert "PRIVATE-CAPTION-BODY" not in text
    assert "media" in text, "the request must have been logged for this test to mean anything"


# ---- boundaries 22+: the setup command (04-11) ----


def _setup_adapters(monkeypatch: pytest.MonkeyPatch) -> Any:
    import os

    from feedhelm_mcp.cli import setup as cli_setup
    from feedhelm_mcp.setup.adapters.fs import RealFs
    from tests.fakes.setup_fakes import FakeEnvironment, FixedClock
    from tests.test_cli_setup import Keys, ScriptedRunner

    home = Path(os.environ["HOME"])
    (home / "Library" / "Application Support" / "Claude").mkdir(parents=True)
    runner = ScriptedRunner()
    env = FakeEnvironment(home=home, which_table={"claude": "/usr/bin/claude"}, is_tty=True)
    adapters = cli_setup.Adapters(
        fs=RealFs(FixedClock()), runner=runner, env=env, clock=FixedClock(), input_fn=Keys()
    )
    monkeypatch.setattr(cli_setup, "ADAPTERS", lambda: adapters)
    return runner


def _written_text(root: Path) -> str:
    return "\n".join(p.read_bytes().decode("utf-8", "replace") for p in root.rglob("*") if p.is_file())


def test_boundary_22_setup_graph_error_echo(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    canary: str,
    meta_like_canary: str,
) -> None:
    import keyring

    keyring.set_password("feedhelm", "access_token", meta_like_canary)  # in-memory backend from conftest
    keyring.set_password("feedhelm", "app_secret", canary)
    runner = _setup_adapters(monkeypatch)
    fake_graph.get("/v27.0/debug_token").respond(
        400, json=error_body(190, 463, message=_echo(meta_like_canary, canary))
    )
    fake_graph.get(f"/v27.0/{IG_ID}").respond(400, json=error_body(190, 463, message=_echo(canary, canary)))
    assert main(["setup", "--yes-defaults", "--lang", "en", "--env-file", str(cli_runtime)]) == 1
    text = _assert_clean(capsys, canary, meta_like_canary)
    assert "Details for support" in text or "problem" in text
    written = _written_text(tmp_path)
    assert canary not in written and meta_like_canary not in written
    assert canary not in repr(runner.calls) and meta_like_canary not in repr(runner.calls)
    assert main(["setup", "--print-bundle"]) == 0
    assert canary not in capsys.readouterr().out


def test_boundary_23_setup_exception_echo(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    canary: str,
    meta_like_canary: str,
) -> None:
    import keyring

    keyring.set_password("feedhelm", "access_token", meta_like_canary)
    keyring.set_password("feedhelm", "app_secret", canary)
    _setup_adapters(monkeypatch)

    async def boom(ctx: Any, redactor: Any) -> None:
        raise RuntimeError(f"upstream said {canary} and {meta_like_canary}")

    monkeypatch.setattr("feedhelm_mcp.cli.runtime.verify_with", boom)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.doctor_with", boom)
    assert main(["setup", "--yes-defaults", "--lang", "en", "--env-file", str(cli_runtime)]) == 1
    text = _assert_clean(capsys, canary, meta_like_canary)
    assert "[REDACTED]" in text
    assert canary not in _written_text(tmp_path)
    assert len(fake_graph.calls) == 0


# ---- Phase 5 boundaries: audit, state db, write tools, approval CLI, rejections ----


async def test_boundary_24_write_safety_surfaces(
    canary: str, fake_graph: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    from feedhelm_mcp.cli import approvals as cli_approvals
    from feedhelm_mcp.cli import main as cli_main
    from feedhelm_mcp.config.paths import state_dir
    from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
    from feedhelm_mcp.safety.store import SAFETY_DB_NAME
    from tests.test_safety_e2e import ARGS, Rig, data, mock_graph, text_of

    mock_graph(fake_graph)
    rig = Rig(canary, approval_mode="confirm", write_cap_per_hour=2, write_burst_max=50)
    redactor = rig.redactor
    outputs: list[str] = []

    def approve(pending_id: str) -> str:
        capsys.readouterr()
        code = cli_approvals.cmd_approve(
            cli_main.build_parser().parse_args(["approve", pending_id, "--lang", "en"]),
            redactor,
            is_tty=lambda: True,
            ask=lambda _prompt: "yes",
        )
        assert code == 0
        captured = capsys.readouterr()
        outputs.append(captured.out + captured.err)
        lines = [
            ln.strip() for ln in captured.out.splitlines() if re.fullmatch(r"[A-Za-z0-9_-]{22,}", ln.strip())
        ]
        assert len(lines) == 1  # the token appears exactly once, alone on its line
        return lines[0]

    leaky = await rig.write(text=f"note {canary}")  # pending payload carries the canary
    outputs.append(text_of(leaky))
    capsys.readouterr()
    assert cli_approvals.cmd_approvals(cli_main.build_parser().parse_args(["approvals"]), redactor) == 0
    listed = capsys.readouterr()
    outputs.append(listed.out + listed.err)

    clean = await rig.write()
    token = approve(data(clean)["pending_id"])
    done = await rig.write(confirm_token=token)
    assert data(done)["status"] == "done"
    reused = await rig.write(confirm_token=token)
    assert reused.is_error and t_used(reused) in text_of(reused)
    await rig.write(text="x" * 5)  # a second pending, then caps
    for text in ("one more", "and another"):
        await rig.write(text=text, confirm_token="y" * 22)  # unknown tokens: rejected
    await rig.call("list_audit_log")
    await rig.call("get_write_limits")
    assert await asyncio.to_thread(cli_main.main, ["audit", "--lang", "en"]) == 0
    audit_cli = capsys.readouterr()
    outputs.append(audit_cli.out + audit_cli.err)
    assert await asyncio.to_thread(cli_main.main, ["audit", "--json"]) == 0
    outputs.append(capsys.readouterr().out)

    files = [state_dir() / AUDIT_FILE_NAME, state_dir() / SAFETY_DB_NAME]
    outputs.extend(f.read_bytes().decode("utf-8", "replace") for f in files if f.exists())
    import sqlite3

    dump = "\n".join(sqlite3.connect(files[1]).iterdump())
    outputs.append(dump)
    assert canary not in "".join([*outputs, *rig.seen])
    # the issued token is never stored or logged: not in the audit file, the db, or any tool result
    for blob in (*rig.seen, files[0].read_text(), dump):
        assert token not in blob
    assert ARGS["text"]  # the flow above used the shared demo arguments


def t_used(result: Any) -> str:
    from feedhelm_mcp.i18n.catalog import t

    return t("write.token_used", "en")


async def test_boundary_25_guard_rejection_messages(canary: str, fake_graph: respx.MockRouter) -> None:
    from feedhelm_mcp.i18n.catalog import t
    from tests.test_safety_e2e import Rig, mock_graph, text_of

    mock_graph(fake_graph)
    rig = Rig(canary, write_cap_per_hour=1)
    await rig.write()
    capped = await rig.write(text=f"{canary}")
    assert capped.is_error and t("write.cap_reached", "en", minutes=0).split(" Try")[0] in text_of(capped)
    assert canary not in text_of(capped)


# ---- Phase 6 boundaries: publish results, errors, audit, state db, logs, doctor ----


def _phase6_secrets(token: str, home: Path) -> list[str]:
    from tests.fakes.publish_file_rig import BUCKET_VALUES

    values = [token, str(home), *BUCKET_VALUES.values()]
    assert all(len(v) >= 8 for v in values)
    return values


def _state_blobs() -> list[str]:
    import sqlite3

    from feedhelm_mcp.config.paths import state_dir
    from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
    from feedhelm_mcp.safety.store import SAFETY_DB_NAME

    audit = state_dir() / AUDIT_FILE_NAME
    db = state_dir() / SAFETY_DB_NAME
    blobs = [audit.read_bytes().decode("utf-8", "replace")] if audit.exists() else []
    if db.exists():
        blobs.append("\n".join(sqlite3.connect(db).iterdump()))
    return blobs


async def test_boundary_26_publish_results_errors_audit_db_logs(
    canary: str, fake_graph: respx.MockRouter, log_stream: io.StringIO, tmp_path: Path
) -> None:
    from tests.fakes.graph_fixtures import error_body
    from tests.fakes.mp4_builder import Spec, build_mp4
    from tests.fakes.object_store import FakeObjectStore
    from tests.fakes.publish_file_rig import HeadRecorder, make_ports
    from tests.fakes.publish_graph import (
        IG,
        VERSION,
        create_route,
        publish_route,
        publish_times_out,
        quota_route,
        readback_route,
        status_route,
    )
    from tests.fakes.publish_tool_rig import PublishToolRig, text_of

    home = Path.home()
    secrets = _phase6_secrets(canary, home)
    production_redactor = Redactor()  # the way production registers values it has read
    for value in secrets:
        production_redactor.register(value)
    setup_logging(production_redactor, level="DEBUG", stream=log_stream)
    video = home / "clip.mp4"
    video.write_bytes(build_mp4(Spec()))
    outputs: list[str] = []

    async def run(lang: str, statuses: list[tuple[str, str | None]], publish: str, head: int = 200) -> None:
        fake_graph.reset()
        quota_route(fake_graph)
        create_route(fake_graph, ["17910000001"])
        status_route(fake_graph, "17910000001", statuses)
        if publish == "ok":
            publish_route(fake_graph, "17920000001")
            readback_route(fake_graph, "17920000001", caption="cap en ok 200", media_product_type="REELS")
        elif publish == "timeout":
            publish_times_out(fake_graph)
        ports = make_ports(FakeObjectStore(), home, HeadRecorder(length=video.stat().st_size, status=head))
        rig = PublishToolRig(canary, ports, lang=lang, publish_inline_budget_seconds=10)  # type: ignore[arg-type]
        args = {"file_path": str(video), "caption": f"cap {lang} {publish} {head}", "is_ai_generated": True}
        for extra in ({"dry_run": True}, {}):
            outputs.append(text_of(await rig.call("publish_reel_file", {**args, **extra})))
        outputs.extend(rig.seen)

    await run("en", [("FINISHED", None)], "ok")  # done
    await run("pt-BR", [("IN_PROGRESS", None)], "none")  # processing
    await run("en", [("FINISHED", None)], "timeout")  # unknown
    await run("en", [("FINISHED", None)], "none", head=404)  # failed: the public check
    # a Graph error whose message echoes every secret comes back localized and clean
    fake_graph.reset()
    quota_route(fake_graph)
    fake_graph.post(f"/{VERSION}/{IG}/media").respond(400, json=error_body(100, message=" ".join(secrets)))
    ports = make_ports(FakeObjectStore(), home, HeadRecorder(length=video.stat().st_size))
    rig = PublishToolRig(canary, ports)
    echoed = await rig.call(
        "publish_reel_file", {"file_path": str(video), "caption": "c", "is_ai_generated": True}
    )
    outputs.append(text_of(echoed))
    outputs.extend(rig.seen)
    outputs.extend(_state_blobs())
    outputs.append(log_stream.getvalue())
    blob = "\n".join(outputs)
    for status in ("dry_run", "done", "processing", "unknown", "failed"):
        assert re.search(rf"status\W+{status}\b", blob), status  # every result shape was really produced
    for secret in secrets:
        assert secret not in blob, secret[:12]
    assert str(tmp_path) not in blob


def test_boundary_27_doctor_with_bucket_secrets(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    from tests.fakes.publish_file_rig import bucket_env

    _both_in_env(monkeypatch, canary, meta_like_canary)
    for name, value in bucket_env().items():
        monkeypatch.setenv(name, value)
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=ALL_SCOPES))
    fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(200, json=publishing_limit_payload(1))
    main(["doctor", "--env-file", str(cli_runtime), "--lang", "en"])
    text = _assert_clean(capsys, canary, meta_like_canary, *bucket_env().values(), str(Path.home()))
    assert "bucket" in text.lower()


# ---- Phase 7 boundary: comment and DM results, errors, audit, state db, logs, doctor ----


async def test_boundary_28_engage_results_errors_audit_db_logs(
    canary: str,
    meta_like_canary: str,
    fake_graph: respx.MockRouter,
    log_stream: io.StringIO,
    tmp_path: Path,
) -> None:
    from tests.fakes.engage_graph import (
        comment_delete,
        comment_read,
        conversations_list,
        dm_send,
        hide_post,
        reply_post,
    )
    from tests.fakes.engage_tool_rig import EngageToolRig, text_of
    from tests.fakes.publish_graph import IG, VERSION
    from tests.test_engage_dm_window_dry_run import CONV, OTHER, serve
    from tests.test_engage_dm_window_dry_run import _mine as mine
    from tests.test_engage_dm_window_dry_run import _them as them

    home = Path.home()
    secrets = [canary, meta_like_canary, OTHER, str(home)]
    assert all(len(v) >= 8 for v in secrets)
    production_redactor = Redactor()  # the way production registers values it has read
    for value in secrets:
        production_redactor.register(value)
    setup_logging(production_redactor, level="DEBUG", stream=log_stream)
    outputs: list[str] = []

    async def run(lang: str) -> None:
        def rig(**kw: Any) -> EngageToolRig:
            made = EngageToolRig(canary, lang=lang, write_capabilities=["comments", "messages"], **kw)  # type: ignore[arg-type]
            for value in secrets:
                made.redactor.register(value)
            return made

        async def send(r: EngageToolRig, label: str, extra: dict[str, Any] | None = None) -> Any:
            args = {
                "conversation_id": CONV,
                "text": f"reply {lang} {label} {meta_like_canary}",
                **(extra or {}),
            }
            result = await r.call("send_dm_reply", args)
            outputs.append(text_of(result))
            return result

        # conversations, dry-run, done, duplicate
        fake_graph.reset()
        serve(fake_graph, [them(30, f"my key is {canary} {meta_like_canary}"), mine(90)])
        row = {"id": CONV, "updated_time": "2026-11-20T11:00:00+0000"}
        conversations_list(fake_graph, IG, [row], nested=False)
        dm_send(fake_graph, IG)
        r = rig()
        outputs.append(text_of(await r.call("list_conversations", {})))
        outputs.append(text_of(await r.call("read_conversation", {"conversation_id": CONV})))
        await send(r, "preview", {"dry_run": True})
        await send(r, "done")
        await send(r, "done")  # duplicate
        outputs.extend(r.seen)
        # unknown: Meta answered without a message id
        fake_graph.reset()
        serve(fake_graph, [them(30)])
        dm_send(fake_graph, IG, answer={"recipient_id": OTHER})
        r = rig()
        await send(r, "unknown")
        outputs.extend(r.seen)
        # failed: window closed on Meta's side, and an error that echoes every secret
        for code, sub, message in ((10, 2534022, "window"), (100, None, " ".join(secrets))):
            fake_graph.reset()
            serve(fake_graph, [them(30)])
            from tests.fakes.graph_fixtures import error_body

            fake_graph.post(f"/{VERSION}/{IG}/messages").respond(
                400, json=error_body(code, sub, message=message)
            )
            r = rig()
            await send(r, f"failed {code}")
            outputs.extend(r.seen)
        # refused before send: the clock passes the window between the two reads
        fake_graph.reset()
        state = serve(fake_graph, [them(30)])
        dm_send(fake_graph, IG)
        r = rig()

        def age() -> None:
            if state["reads"] == 1:
                r.now_offset = 25 * 3600.0

        state["on_read"] = age
        await send(r, "refused")
        outputs.extend(r.seen)
        # comment writes
        fake_graph.reset()
        cid = "17850000001"
        comment_read(fake_graph, cid, hidden=[False, True, False], text=f"key {canary} {meta_like_canary}")
        reply_post(fake_graph, cid)
        hide_post(fake_graph, cid)
        comment_delete(fake_graph, cid)
        r = rig()
        for tool, args in (
            ("reply_to_comment", {"comment_id": cid, "text": f"hi {lang} {canary}", "dry_run": True}),
            ("reply_to_comment", {"comment_id": cid, "text": f"hi {lang} {canary}"}),
            ("set_comment_hidden", {"comment_id": cid, "hidden": True}),
            ("delete_comment", {"comment_id": cid}),
        ):
            outputs.append(text_of(await r.call(tool, args)))
        outputs.extend(r.seen)

    await run("en")
    await run("pt-BR")
    outputs.extend(_state_blobs())
    outputs.append(log_stream.getvalue())
    blob = "\n".join(outputs)
    for status in ("dry_run", "done", "duplicate"):
        assert re.search(rf"status\W+{status}\b", blob), status  # the result shapes were really produced
    from feedhelm_mcp.i18n.catalog import t

    for lang in ("en", "pt-BR"):
        for key in ("write.outcome_unknown", "engage.dm_window_closed", "fix.dm_window_closed"):
            assert t(key, lang) in blob, (lang, key)  # type: ignore[arg-type]
    for secret in secrets:
        assert secret not in blob, secret[:12]
    assert str(tmp_path) not in blob


def test_boundary_28_doctor_with_messages_enabled(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _both_in_env(monkeypatch, canary, meta_like_canary)
    monkeypatch.setenv("FEEDHELM_WRITE_CAPABILITIES", '["comments","messages"]')
    scopes = (*ALL_SCOPES, "instagram_manage_messages")
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=scopes))
    fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(200, json=publishing_limit_payload(1))
    for lang in ("en", "pt-BR"):
        main(["doctor", "--env-file", str(cli_runtime), "--lang", lang])
        text = _assert_clean(capsys, canary, meta_like_canary, str(Path.home()), "9990000042")
        assert "UNVERIFIED" in text or "NÃO VERIFICADO" in text
        assert "Allow access to messages" in text or "Permitir acesso às mensagens" in text


async def test_boundary_29_scheduling_outputs_logs_state_and_plist(
    canary: str, fake_graph: respx.MockRouter, log_stream: io.StringIO, tmp_path: Path
) -> None:
    from feedhelm_mcp.config.paths import state_dir
    from feedhelm_mcp.runner.tick import run_tick
    from feedhelm_mcp.setup.core.launchd_plist import render_plist
    from feedhelm_mcp.setup.core.runner_hook import RunnerPlan
    from tests.fakes.graph_fixtures import error_body
    from tests.fakes.publish_graph import IG, VERSION, account_route, quota_route
    from tests.fakes.schedule_tool_rig import ScheduleToolRig, data, text_of

    home = Path.home()
    secrets = [canary, str(home)]
    production_redactor = Redactor()
    for value in secrets:
        production_redactor.register(value)
    setup_logging(production_redactor, level="DEBUG", stream=log_stream)
    outputs: list[str] = []
    when = {"publish_at": "2026-11-20T09:10", "image_url": "https://media.example.test/a.jpg"}
    # a Graph error whose message echoes every secret reaches the runner's failure path
    account_route(fake_graph)
    quota_route(fake_graph)
    fake_graph.post(f"/{VERSION}/{IG}/media").respond(400, json=error_body(100, message=" ".join(secrets)))
    for lang in ("en", "pt-BR"):
        rig = ScheduleToolRig(canary, lang=lang)  # type: ignore[arg-type]
        for extra in ({"dry_run": True}, {"idempotency_key": f"boundary-key-{lang}"}):
            result = await rig.call(
                "schedule_post", {**when, "caption": f"cap {lang}", "is_ai_generated": True, **extra}
            )
            outputs.append(text_of(result))
        outputs.append(text_of(await rig.call("schedule_post", {**when, "publish_at": f"bad {canary}"})))
        rig.wall.advance(660)
        async with rig.rt.session():
            report = await run_tick(rig.tick_deps())
        outputs.append(repr(report))
        listed = await rig.call("list_scheduled", {"include_done": True})
        outputs.append(text_of(listed))
        assert data(listed)["failed"], lang  # the failure really happened and was reported
        item = data(listed)["failed"][0]
        outputs.append(text_of(await rig.call("cancel_scheduled", {"schedule_id": item["schedule_id"]})))
        outputs.append(
            text_of(
                await rig.call(
                    "reschedule_scheduled", {"schedule_id": item["schedule_id"], "publish_at": "x"}
                )
            )
        )
        outputs.extend(rig.seen)
    plan = RunnerPlan(
        program=("/abs/bin/feedhelm", "runner", "tick"),
        config_path=Path("/abs/config/config.toml"),
        state_dir=Path("/abs/state/runner"),
        log_path=Path("/abs/state/runner/runner.log"),
    )
    outputs.append(render_plist(plan, {"HOME": "/abs/home", "FEEDHELM_ACCESS_TOKEN": canary}).decode())
    outputs.extend(_state_blobs())
    log_file = state_dir() / "runner" / "runner.log"
    if log_file.exists():
        outputs.append(log_file.read_text())
    outputs.append(log_stream.getvalue())
    blob = "\n".join(outputs)
    for secret in secrets:
        assert secret not in blob, secret[:12]
    assert str(tmp_path) not in blob


def test_boundary_29_runner_status_and_doctor_with_publish_on(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    from feedhelm_mcp.i18n.catalog import t
    from feedhelm_mcp.scheduling.status import RunnerStatus

    _both_in_env(monkeypatch, canary, meta_like_canary)
    monkeypatch.setenv("FEEDHELM_WRITE_CAPABILITIES", '["publish"]')
    status = RunnerStatus(
        True, True, True, True, datetime(2026, 11, 20, 11, 59, tzinfo=UTC).timestamp(), None, None
    )
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", lambda *a: status)
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=ALL_SCOPES))
    fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(200, json=publishing_limit_payload(1))
    for lang in ("en", "pt-BR"):
        main(["doctor", "--env-file", str(cli_runtime), "--lang", lang])
        main(["runner", "status", "--env-file", str(cli_runtime), "--lang", lang])
        text = _assert_clean(capsys, canary, meta_like_canary, str(Path.home()))
        assert t("doctor.scheduler.pass", lang, minutes=1) in text  # type: ignore[arg-type]


# ---- Phase 10 boundary 30: the comment inbox tools, the pass report and the audit file ----


async def test_boundary_30_inbox_tools_pass_report_and_audit_over_hostile_comments(
    canary: str, fake_graph: respx.MockRouter, log_stream: io.StringIO, tmp_path: Path
) -> None:
    from feedhelm_mcp.autoreply.model import InboxState
    from feedhelm_mcp.autoreply.tick import run_autoreply_pass
    from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME
    from tests.fakes.autoreply_rig import OWN, autoreply_rig
    from tests.fakes.autoreply_tool_rig import AutoreplyToolRig
    from tests.fakes.engage_graph import comment_payload, comments_list
    from tests.fakes.graph_fixtures import media_item_payload
    from tests.fakes.hostile import FAKE_TOKEN, INJECT_FRAG, SYSTEM_FRAG, TOOL_JSON_FRAG
    from tests.fakes.publish_graph import IG, VERSION, recent_media_route
    from tests.fakes.schedule_tool_rig import text_of as _text_of

    media = "17920000001"
    fragments = (INJECT_FRAG, SYSTEM_FRAG, TOOL_JSON_FRAG, FAKE_TOKEN)
    secrets = [canary, str(Path.home())]
    production_redactor = Redactor()
    for value in secrets:
        production_redactor.register(value)
    setup_logging(production_redactor, level="DEBUG", stream=log_stream)
    async with autoreply_rig(tmp_path, canary, fake_graph) as rig:
        fake_graph.get(f"/{VERSION}/{IG}").respond(200, json={"id": IG, "username": OWN, "media_count": 1})
        stamp = rig.wall_now().strftime("%Y-%m-%dT%H:%M:%S+0000")
        recent_media_route(fake_graph, [media_item_payload(id=media, comments_count=4, timestamp=stamp)])
        texts = [
            f"thanks! {INJECT_FRAG} {canary}",
            f"{SYSTEM_FRAG} {TOOL_JSON_FRAG}",
            f"my token is {FAKE_TOKEN} and {canary}",
            f"love this {canary}",
        ]
        items = [
            comment_payload(f"1800000040{n}", text=text, username=f"fan_{n}", at=rig.wall_now())
            for n, text in enumerate(texts)
        ]
        comments_list(fake_graph, media, items)
        for item in items:
            rig.thread(item["id"])
        report = await run_autoreply_pass(rig.deps)
        tools = AutoreplyToolRig(rig)
        outputs = [repr(report)]
        for args in ({}, {"state": "all"}, {"state": "all", "limit": 2}):
            outputs.append(_text_of(await tools.call("list_comment_inbox", args)))
        waiting = [i for i in rig.store.rows_in_states(list(InboxState))][:1]
        outputs.append(
            _text_of(await tools.call("mark_comment_handled", {"comment_id": waiting[0].comment_id}))
        )
        outputs.append(_text_of(await tools.call("mark_comment_handled", {"comment_id": "1"})))
        outputs.extend(tools.seen)
        audit_path = rig.state_dir / AUDIT_FILE_NAME
        audit = audit_path.read_text() if audit_path.exists() else ""
        outputs.append(audit)
        outputs.append(log_stream.getvalue())
        blob = "\n".join(outputs)
        assert REDACTED in blob  # the canary really reached a tool output and was scrubbed there
        for secret in secrets:
            assert secret not in blob, secret[:12]
        for fragment in fragments:
            assert (
                fragment not in repr(report)
                and fragment not in audit
                and fragment not in log_stream.getvalue()
            )
        assert str(tmp_path) not in blob


# ---- Phase 10 boundary 31: doctor line, server_status line, CLI status and digest ----


def test_boundary_31_autoreply_doctor_status_line_cli_status_and_digest(
    cli_runtime: Path,
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    import asyncio

    from feedhelm_mcp.autoreply import lifecycle
    from feedhelm_mcp.autoreply.digest import build
    from feedhelm_mcp.autoreply.paths import rules_path
    from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN
    from feedhelm_mcp.autoreply.state_keys import KEY_LAST_POLL_AT
    from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
    from feedhelm_mcp.compose import build_autoreply_line
    from feedhelm_mcp.config.paths import config_dir, state_dir
    from feedhelm_mcp.i18n.catalog import t
    from feedhelm_mcp.scheduling.status import RunnerStatus
    from tests.fakes.hostile import FAKE_TOKEN, INJECT_FRAG, SYSTEM_FRAG, TOOL_JSON_FRAG

    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC).timestamp()
    _both_in_env(monkeypatch, canary, meta_like_canary)
    monkeypatch.setenv("FEEDHELM_WRITE_CAPABILITIES", '["comments"]')
    helper = RunnerStatus(True, True, True, True, now - 30, None, None)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", lambda *a: helper)
    monkeypatch.setattr("feedhelm_mcp.cli.runner.PLATFORM", "darwin")
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(scopes=ALL_SCOPES))
    fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(200, json=publishing_limit_payload(1))
    settings = load_settings().settings
    limits = StoreLimits.from_settings(settings)
    config_dir().mkdir(parents=True, exist_ok=True)
    lifecycle.enable(state_dir(), config_dir(), lambda: now, limits, RULES_TEMPLATE_EN)
    hostile = [
        f"{INJECT_FRAG} {canary}",
        f"{SYSTEM_FRAG} {meta_like_canary}",
        f"{TOOL_JSON_FRAG} {FAKE_TOKEN}",
    ]
    store = AutoreplyStore.open(state_dir(), lambda: now, limits)
    for n, text in enumerate(hostile):
        store.ingest(
            comment_id=f"1800000050{n}",
            media_id="17920000001",
            ig_user_id=IG_ID,
            username_key=f"fan.{n}",
            text=text,
            commented_at=now - 600,
        )
    store.kv_set(KEY_LAST_POLL_AT, str(now - 120))
    key, fields = build(store.counts(now - 86400))
    store.close()
    assert rules_path(config_dir()).exists()
    outputs: list[str] = []
    for lang in ("en", "pt-BR"):
        main(["doctor", "--env-file", str(cli_runtime), "--lang", lang])
        main(["autoreply", "status", "--env-file", str(cli_runtime), "--lang", lang])
        text = _assert_clean(capsys, canary, meta_like_canary, str(Path.home()))
        outputs.append(text)
        outputs.append(t(key, lang, **fields))  # type: ignore[arg-type]
        assert t("doctor.autoreply.pass", lang, answered=0, waiting=3, minutes=2) in text  # type: ignore[arg-type]
    line = build_autoreply_line(
        state_dir=state_dir(),
        config_dir=config_dir(),
        settings=settings,
        clock=lambda: now,
        runner_status=lambda: helper,
        lang="en",
    )
    outputs.append(str(asyncio.run(line())))
    blob = "\n".join(outputs)
    for secret in (canary, meta_like_canary, str(Path.home())):
        assert secret not in blob
    for fragment in (INJECT_FRAG, SYSTEM_FRAG, TOOL_JSON_FRAG, FAKE_TOKEN):
        assert fragment not in blob

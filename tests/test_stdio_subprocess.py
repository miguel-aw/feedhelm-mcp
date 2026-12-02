"""A real `serve` subprocess over pipes: only JSON-RPC on stdout, no canary anywhere."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.stdio_driver import SessionResult, initialize_message, isolated_env, run_session

NOISY = str(Path(__file__).parent / "stdio_noisy_server.py")
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def _call(request_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


def _session(
    argv: list[str], tmp_path: Path, token: str | None, calls: list[dict[str, Any]]
) -> SessionResult:
    messages = [initialize_message(), INITIALIZED, *calls]
    return run_session(argv, isolated_env(tmp_path, token), tmp_path, messages)


def test_stdio_only_protocol_and_no_canary(tmp_path: Path, canary: str) -> None:
    result = _session(
        [sys.executable, "-m", "feedhelm_mcp", "serve"],
        tmp_path,
        canary,
        [
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            _call(3, "server_status", {}),
            _call(4, "server_status", {"verbose": canary}),
            _call(5, "nope", {}),
        ],
    )
    for line in result.stdout_lines:
        assert json.loads(line)["jsonrpc"] == "2.0"
    assert canary not in result.blob
    tools = result.response(2)["result"]["tools"]
    status = next(t for t in tools if t["name"] == "server_status")
    assert status["annotations"]["readOnlyHint"] is True
    structured = result.response(3)["result"]["structuredContent"]
    assert structured["token_configured"] is True
    assert structured["token_source"] == "env"
    for request_id in (4, 5):
        response = result.response(request_id)
        assert "result" in response or "error" in response
    assert result.returncode == 0


@pytest.mark.parametrize("protocol", ["2024-11-05", "2025-06-18", "2025-11-25"])
def test_protocol_versions_negotiate(tmp_path: Path, protocol: str) -> None:
    result = run_session(
        [sys.executable, "-m", "feedhelm_mcp", "serve"],
        isolated_env(tmp_path, None),
        tmp_path,
        [initialize_message(1, protocol)],
    )
    assert "result" in result.response(1)


def test_noisy_child_output_goes_to_stderr(tmp_path: Path, canary: str) -> None:
    result = _session([sys.executable, NOISY], tmp_path, canary, [_call(2, "child_echo", {})])
    assert b"child-output" not in b"".join(result.stdout_lines)
    assert b"child-output" in result.stderr
    for line in result.stdout_lines:
        assert json.loads(line)["jsonrpc"] == "2.0"


def test_buffered_print_reaches_stdout_documenting_t20(tmp_path: Path, canary: str) -> None:
    result = _session([sys.executable, NOISY], tmp_path, canary, [_call(2, "buffered_print", {})])
    stdout = b"".join(result.stdout_lines)
    assert b"stray-line" in stdout, (
        "a buffered print no longer reaches stdout: re-check research Pitfall 3 and whether ruff T20 "
        "is still the right guard"
    )


def test_crash_traceback_scrubbed_on_stderr(tmp_path: Path, canary: str) -> None:
    result = _session([sys.executable, NOISY], tmp_path, canary, [_call(2, "boom", {})])
    stderr = result.stderr.decode(errors="replace")
    assert "ValueError" in stderr
    assert "[REDACTED]" in stderr
    assert canary not in result.blob
    response = result.response(2)
    assert canary not in json.dumps(response)


def test_stdio_lists_read_only_tools(tmp_path: Path, canary: str) -> None:
    result = _session(
        [sys.executable, "-m", "feedhelm_mcp", "serve"],
        tmp_path,
        canary,
        [{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}],
    )
    for line in result.stdout_lines:
        assert json.loads(line)["jsonrpc"] == "2.0"
    tools = {t["name"]: t for t in result.response(2)["result"]["tools"]}
    assert set(tools) == {
        "server_status",
        "verify_account",
        "get_publishing_quota",
        "list_media",
        "get_media",
        "get_container_status",
        "get_media_insights",
        "get_account_insights",
        "list_comments",
        "list_comment_replies",
        "list_tagged_media",
        "get_mention",
        "get_public_business_profile",
        "list_collaboration_invites",
        "list_collaborative_media",
        "list_stories",
        "list_audit_log",
        "get_write_limits",
    }
    for name, tool in tools.items():
        assert tool["annotations"]["readOnlyHint"] is True, name
        assert tool["annotations"]["destructiveHint"] is False, name
    for name in ("get_media_insights", "get_account_insights"):
        assert "[EXPERIMENTAL]" in tools[name]["title"], name
    for name in (
        "list_comments",
        "list_comment_replies",
        "list_stories",
    ):  # verified live 2026-11-22/23, 12-02
        assert "[EXPERIMENTAL]" not in tools[name]["title"], name
    assert canary not in result.blob
    assert result.returncode == 0

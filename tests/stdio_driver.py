"""Lockstep JSON-RPC driver for a real stdio subprocess. Not a test module."""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class SessionResult:
    stdout_lines: list[bytes]
    stderr: bytes
    returncode: int

    def parsed(self) -> list[Any]:
        return [json.loads(line) for line in self.stdout_lines]

    def response(self, request_id: int) -> dict[str, Any]:
        for line in self.stdout_lines:
            data = json.loads(line)
            if isinstance(data, dict) and data.get("id") == request_id:
                return data
        raise AssertionError(f"no response with id {request_id}")

    @property
    def blob(self) -> str:
        return b"".join(self.stdout_lines).decode(errors="replace") + self.stderr.decode(errors="replace")


def isolated_env(tmp_path: Path, token: str | None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "cfg"),
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
    }
    if token is not None:
        env["FEEDHELM_ACCESS_TOKEN"] = token
    return env


def initialize_message(request_id: int = 1, protocol: str = "2025-06-18") -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": protocol,
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    }


def run_session(
    argv: list[str],
    env: dict[str, str],
    cwd: Path,
    messages: list[dict[str, Any]],
    timeout: float = 20.0,
) -> SessionResult:
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=cwd,
    )
    assert proc.stdin is not None
    assert proc.stdout is not None
    lines: list[bytes] = []
    try:
        for message in messages:
            proc.stdin.write((json.dumps(message) + "\n").encode())
            proc.stdin.flush()
            if "id" not in message:
                continue
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise AssertionError("server closed stdout early")
                lines.append(line)
                try:
                    if json.loads(line).get("id") == message["id"]:
                        break
                except (ValueError, AttributeError):
                    continue  # a non-JSON stray line is kept in `lines` and asserted on by the caller
        proc.stdin.close()
        proc.stdin = None
        rest, err = proc.communicate(timeout=timeout)
    except BaseException:
        proc.kill()
        proc.communicate()
        raise
    lines += rest.splitlines(keepends=True)
    return SessionResult(stdout_lines=lines, stderr=err, returncode=proc.returncode)

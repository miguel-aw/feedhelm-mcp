"""Guards proving the test harness isolates network, keychain, HOME and env."""

import os
import re
import socket
from pathlib import Path

import httpx
import keyring
import pytest
import respx

from tests.fakes.keyring_memory import InMemoryKeyring


def test_keyring_is_fake() -> None:
    assert isinstance(keyring.get_keyring(), InMemoryKeyring)
    keyring.set_password("svc", "user", "value")
    assert keyring.get_password("svc", "user") == "value"
    assert os.environ["PYTHON_KEYRING_BACKEND"] == "keyring.backends.null.Keyring"


def test_home_is_isolated(tmp_path: Path) -> None:
    assert Path.home().is_relative_to(tmp_path)
    assert Path(os.environ["HOME"]).is_relative_to(tmp_path)
    assert Path(os.environ["XDG_CONFIG_HOME"]).is_relative_to(tmp_path)


def test_instagram_env_cleared() -> None:
    assert not [key for key in os.environ if key.startswith("FEEDHELM_")]


def test_socket_guard_blocks_remote() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match="network disabled in tests"):
            sock.connect(("203.0.113.1", 443))
        with pytest.raises(RuntimeError, match="network disabled in tests"):
            socket.create_connection(("203.0.113.1", 443), timeout=1)
    finally:
        sock.close()


def test_socket_guard_allows_loopback() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        client.connect(server.getsockname())
    finally:
        client.close()
        server.close()


async def test_fake_graph_blocks_unmocked_host(fake_graph: respx.MockRouter) -> None:
    fake_graph.get("/v1/ping").respond(200, json={"ok": True})
    async with httpx.AsyncClient() as client:
        response = await client.get("https://graph.facebook.com/v1/ping")
        assert response.json() == {"ok": True}
        with pytest.raises(respx.models.AllMockedAssertionError):
            await client.get("https://example.invalid/anything")


def test_canary_is_runtime_built(canary: str, meta_like_canary: str) -> None:
    assert re.fullmatch(r"CANARY-[0-9a-f]{32}", canary)
    assert re.fullmatch(r"EAA[A-Za-z0-9]{40}", meta_like_canary)

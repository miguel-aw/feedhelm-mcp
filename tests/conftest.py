"""Shared fixtures: every test is isolated from network, keychain, HOME and env."""

import ipaddress
import os
import random
import secrets
import socket
import string
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import keyring
import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.http import build_async_client
from feedhelm_mcp.graph.pacing import RequestPacer
from feedhelm_mcp.graph.retry import RetryPolicy
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.runtime import ReadRuntime
from tests.fakes.clock import FakeClock, FakeWallClock
from tests.fakes.keyring_memory import InMemoryKeyring

_ENV_PREFIX = "FEEDHELM_"
_GRAPH_BASE_URL = "https://graph.facebook.com"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for key in [k for k in os.environ if k.startswith(_ENV_PREFIX)]:
        monkeypatch.delenv(key)
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    cwd = tmp_path / "cwd"
    for directory in (home, xdg, cwd):
        directory.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")
    monkeypatch.chdir(cwd)
    yield


@pytest.fixture(autouse=True)
def _fake_keyring() -> Iterator[None]:
    previous = keyring.get_keyring()
    keyring.set_keyring(InMemoryKeyring())
    try:
        yield
    finally:
        keyring.set_keyring(previous)


def _is_blocked(address: Any) -> bool:
    """True for a non-loopback IP address tuple; AF_UNIX paths and loopback pass."""
    if not isinstance(address, tuple) or not address:
        return False
    host = address[0]
    if not isinstance(host, str):
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        # A hostname: only "localhost" is allowed, anything else would need DNS.
        return host != "localhost"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect
    real_create_connection = socket.create_connection

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6) and _is_blocked(address):
            raise RuntimeError("network disabled in tests")
        real_connect(self, address)

    def guarded_create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        if _is_blocked(address):
            raise RuntimeError("network disabled in tests")
        return real_create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)


@pytest.fixture(autouse=True)
def _no_real_launchctl(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any child process whose program is launchctl fails the test: nothing may touch the real launchd."""
    real_run = subprocess.run

    def guarded_run(args: Any, *a: Any, **kw: Any) -> Any:
        program = args if isinstance(args, str) else (args[0] if args else "")
        if str(program).endswith("launchctl"):
            pytest.fail("a test tried to run the real launchctl; use FakeCommandRunner")
        return real_run(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", guarded_run)


@pytest.fixture
def canary() -> str:
    return "CANARY-" + uuid.uuid4().hex


@pytest.fixture
def meta_like_canary() -> str:
    alphabet = string.ascii_letters + string.digits
    return "EAA" + "".join(secrets.choice(alphabet) for _ in range(40))


@pytest.fixture
def fake_graph() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=_GRAPH_BASE_URL, assert_all_called=False, assert_all_mocked=True) as router:
        yield router


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def graph_redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def graph_settings() -> Settings:
    return Settings()


async def _open_client(
    settings: Settings,
    redactor: Redactor,
    clock: FakeClock,
    token: SecretStr | None,
) -> AsyncIterator[GraphClient]:
    async with build_async_client(settings) as http:
        yield GraphClient(
            http,
            settings,
            token,
            redactor,
            RequestPacer(1.0, clock=clock.now, sleep=clock.sleep),
            RetryPolicy(),
            sleep=clock.sleep,
            rng=random.Random(0),  # noqa: S311 - deterministic jitter in tests
        )


@pytest.fixture
async def graph_client(
    graph_settings: Settings,
    graph_redactor: Redactor,
    fake_clock: FakeClock,
    meta_like_canary: str,
) -> AsyncIterator[GraphClient]:
    graph_redactor.register(meta_like_canary)
    async for client in _open_client(graph_settings, graph_redactor, fake_clock, SecretStr(meta_like_canary)):
        yield client


@pytest.fixture
async def graph_client_no_token(
    graph_settings: Settings, graph_redactor: Redactor, fake_clock: FakeClock
) -> AsyncIterator[GraphClient]:
    async for client in _open_client(graph_settings, graph_redactor, fake_clock, None):
        yield client


@pytest.fixture
def read_settings() -> Settings:
    return Settings(ig_user_id="1784000000")


@pytest.fixture
def read_runtime(
    read_settings: Settings, graph_redactor: Redactor, fake_clock: FakeClock, meta_like_canary: str
) -> ReadRuntime:
    graph_redactor.register(meta_like_canary)
    return ReadRuntime(
        read_settings,
        SecretStr(meta_like_canary),
        graph_redactor,
        "en",
        token_source="env",
        clock=fake_clock.now,
        sleep=fake_clock.sleep,
    )


@pytest.fixture
def read_runtime_no_token(
    read_settings: Settings, graph_redactor: Redactor, fake_clock: FakeClock
) -> ReadRuntime:
    return ReadRuntime(
        read_settings,
        None,
        graph_redactor,
        "en",
        token_source=None,
        clock=fake_clock.now,
        sleep=fake_clock.sleep,
    )


@pytest.fixture
def safety_state(tmp_path: Path) -> tuple[Path, FakeWallClock]:
    """A tmp state dir (never the real one) and a deterministic UTC wall clock."""
    directory = tmp_path / "state" / "feedhelm"
    directory.mkdir(parents=True, exist_ok=True)
    return directory, FakeWallClock()


@pytest.fixture
def get_only_graph() -> Iterator[respx.MockRouter]:
    """A fake Graph that records, and at teardown fails the test on, any non-GET request.

    Dry-run code must run against this fixture. A test that provokes a violation on purpose
    clears `router.forbidden_calls` before it ends.
    """
    forbidden: list[str] = []

    def forbid(request: Any) -> Any:
        forbidden.append(f"{request.method} {request.url.path}")
        raise AssertionError(f"non-GET request in a read-only test: {request.method} {request.url.path}")

    with respx.mock(base_url=_GRAPH_BASE_URL, assert_all_called=False, assert_all_mocked=True) as router:
        router.route(method__in=["POST", "PUT", "PATCH", "DELETE"]).mock(side_effect=forbid)
        router.forbidden_calls = forbidden  # type: ignore[attr-defined]
        yield router
    assert forbidden == [], f"dry-run path sent a write: {forbidden}"

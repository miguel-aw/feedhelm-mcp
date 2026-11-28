"""One composition of the publish stack for `serve` and the runner, with no MCP SDK."""

import os
import subprocess
import sys
from pathlib import Path

from pydantic import SecretStr

from feedhelm_mcp.compose import PublishStack, compose_publish
from feedhelm_mcp.config.settings import LoadedSettings, load_settings
from feedhelm_mcp.credentials.provider import TokenLookup
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.wiring import LazyGuard
from tests.fakes.clock import FakeClock


class _Provider:
    def __init__(self, token: str | None) -> None:
        self._token = token

    def get_secret(self, name: object) -> TokenLookup | None:
        return None

    def get_token(self) -> TokenLookup | None:
        if self._token is None:
            return None
        return TokenLookup(value=SecretStr(self._token), source="env")


def _loaded(tmp_path: Path) -> LoadedSettings:
    return load_settings(config_file=tmp_path / "none.toml", env_file=None, overrides={})


def test_compose_returns_the_whole_stack(tmp_path: Path, canary: str) -> None:
    redactor = Redactor()
    redactor.register(canary)
    loaded = _loaded(tmp_path)
    stack = compose_publish(loaded, _Provider(canary), redactor)
    assert isinstance(stack, PublishStack)
    assert isinstance(stack.guard, LazyGuard)
    assert stack.token_source == "env"
    assert stack.runtime.settings is loaded.settings
    assert stack.deps.jobs is not None and stack.deps.cleanup is not None
    assert stack.file_ports.home() == Path(os.environ["HOME"])


def test_compose_without_a_token_still_builds(tmp_path: Path) -> None:
    stack = compose_publish(_loaded(tmp_path), _Provider(None), Redactor())
    assert stack.token_source is None


def test_compose_takes_injected_clocks_and_lock_wait(tmp_path: Path, canary: str) -> None:
    fake = FakeClock(0.0)
    stack = compose_publish(
        _loaded(tmp_path),
        _Provider(canary),
        Redactor(),
        lock_wait_seconds=0.0,
        monotonic=fake.now,
        sleep=fake.sleep,
    )
    assert stack.deps.monotonic == fake.now
    assert stack.deps.sleep == fake.sleep


def test_importing_compose_does_not_load_the_sdk() -> None:
    code = (
        "import sys; import feedhelm_mcp.compose; "
        "bad = [m for m in sys.modules if m == 'mcp' or m.startswith('mcp.') or m == 'mcp_types']; "
        "sys.exit(1 if bad else 0)"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("FEEDHELM_")}
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    proc = subprocess.run([sys.executable, "-c", code], env=env, check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr

"""Helpers for the `autoreply` command tests: a tmp home, a config file, fake terminal answers.

Everything lives under the isolated temp directories of the autouse fixtures: no real state or
config folder, no real launchd, no network.
"""

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.killswitch import KEY_ENABLED_AT
from feedhelm_mcp.autoreply.paths import rules_path
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
from feedhelm_mcp.cli import autoreply as cli_autoreply
from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.cli import runner as cli_runner
from feedhelm_mcp.config.paths import config_dir, state_dir
from feedhelm_mcp.config.settings import Settings

HELPER_LABEL = "local.feedhelm.runner"
FAKE_TOKEN = "fake-token-for-tests-0001"


@dataclass
class Terminal:
    """Scripted answers; fails loudly when the command asks for more than expected."""

    answers: list[str]
    asked: int = 0

    def __call__(self, prompt: str = "") -> str:
        self.asked += 1
        if not self.answers:
            raise AssertionError("the command asked for input that was not scripted")
        return self.answers.pop(0)


@dataclass
class CliEnv:
    config_file: Path
    home: Path

    @property
    def rules(self) -> Path:
        return rules_path(config_dir())

    @property
    def state(self) -> Path:
        return state_dir()

    def plist(self) -> Path:
        return self.home / "Library" / "LaunchAgents" / f"{HELPER_LABEL}.plist"


def make_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    comments: bool = True,
    token: bool = True,
    helper: bool = True,
    platform: str = "darwin",
    ai: bool = False,
) -> CliEnv:
    home = Path(os.environ["HOME"])
    caps = '["comments"]' if comments else "[]"
    config_file = config_dir() / "config.toml"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    extra = (
        'autoreply_capabilities = ["auto_reply_ai"]\nautoreply_ai_command = ["/opt/tools/draft-reply"]\n'
        if ai
        else ""
    )
    config_file.write_text(
        f'write_capabilities = {caps}\nig_user_id = "1784000000"\n{extra}', encoding="utf-8"
    )
    if token:
        monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", FAKE_TOKEN)
    monkeypatch.setattr(cli_runner, "PLATFORM", platform)
    env = CliEnv(config_file, home)
    if helper:
        env.plist().parent.mkdir(parents=True, exist_ok=True)
        env.plist().write_text("<plist/>", encoding="utf-8")
    return env


def run(
    monkeypatch: pytest.MonkeyPatch,
    env: CliEnv,
    *argv: str,
    tty: bool = True,
    answers: Sequence[str] = (),
    lang: str = "en",
) -> tuple[Terminal, Callable[[], int]]:
    """Prepare a call of `feedhelm autoreply <argv>`; returns the terminal and the runner."""
    terminal = Terminal(list(answers))
    monkeypatch.setattr(cli_autoreply, "_stdin_isatty", lambda: tty)
    monkeypatch.setattr("builtins.input", terminal)
    full = ["autoreply", *argv, "--lang", lang]
    return terminal, lambda: cli_main.main(full)


def open_store(settings: Settings | None = None) -> AutoreplyStore:
    limits = StoreLimits.from_settings(settings or Settings())
    return AutoreplyStore.open(state_dir(), lambda: 1_000_000.0, limits)


def consent_row(store: AutoreplyStore) -> str | None:
    return store.kv_get(KEY_ENABLED_AT)


def files_under(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_file() or p.is_symlink()}

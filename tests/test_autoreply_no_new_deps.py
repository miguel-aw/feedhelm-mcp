"""Phase 10 adds no dependency: the list is pinned (a new one is a human gate, D-09)."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RUNTIME = frozenset({"mcp", "httpx", "pydantic", "pydantic-settings", "python-dotenv"})
OPTIONAL = {"keyring": frozenset({"keyring"}), "s3": frozenset({"boto3"})}
DEV = frozenset({"pytest", "pytest-asyncio", "respx", "ruff", "mypy"})

HINT = "a new dependency is a human gate (D-09): stop and ask the owner before adding it"


def _name(spec: str) -> str:
    return re.split(r"[<>=!~\[; ]", spec.strip(), maxsplit=1)[0].lower()


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_runtime_dependencies_are_pinned() -> None:
    names = frozenset(_name(s) for s in _pyproject()["project"]["dependencies"])
    assert names == RUNTIME, HINT


def test_optional_dependencies_are_pinned() -> None:
    optional = _pyproject()["project"]["optional-dependencies"]
    found = {group: frozenset(_name(s) for s in specs) for group, specs in optional.items()}
    assert found == OPTIONAL, HINT


def test_dev_dependencies_are_pinned() -> None:
    dev = _pyproject()["dependency-groups"]["dev"]
    assert frozenset(_name(s) for s in dev) == DEV, HINT

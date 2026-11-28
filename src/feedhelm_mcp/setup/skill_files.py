"""Load the packaged Claude skill from package data (installed wheel or source tree alike)."""

from collections.abc import Iterable
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Final

SKILL_ROOT_NAME: Final = "feedhelm-connect"
ENTRY_FILE: Final = "SKILL.md"
_IGNORED_PARTS: Final = ("__pycache__",)


def skill_file_order(names: Iterable[str]) -> list[str]:
    """SKILL.md first, everything else alphabetical (so references stay stable)."""
    return sorted(names, key=lambda name: (name != ENTRY_FILE, name))


def _walk(node: Traversable, prefix: str, found: dict[str, bytes]) -> None:
    for child in node.iterdir():
        if child.name in _IGNORED_PARTS:
            continue
        rel = f"{prefix}{child.name}"
        if child.is_dir():
            _walk(child, f"{rel}/", found)
        else:
            found[rel] = child.read_bytes()


def load_skill_files() -> dict[str, bytes]:
    """Relative posix path -> content, in `skill_file_order`."""
    found: dict[str, bytes] = {}
    _walk(files("feedhelm_mcp.setup") / "skill" / SKILL_ROOT_NAME, "", found)
    return {name: found[name] for name in skill_file_order(found)}

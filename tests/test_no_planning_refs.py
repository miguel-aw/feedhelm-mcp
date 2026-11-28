"""Shipped comments and docstrings must not cite private planning artifacts."""

import ast
import io
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PREFIXES = "CLI|DOC|ENG|FND|MCP|PUB|READ|REL|SAFE|SCHED|SETUP"
PLANNING_REF = re.compile(
    r"\b[Pp]hases?\s+\d+"
    r"|(?<![\w.-])\d{2}-\d{2}(?![\w-])"
    rf"|\b(?:{PREFIXES})-\d{{2}}\b"
    r"|\bOQ\d+(?:-[A-Z])?\b"
    r"|\bAssumptions?\s+A\d+"
    r"|\bA\d+ \(owner-verify\)"
    r"|owner-verify"
    r"|owner's (?:live )?notes"
)


def collect(path: Path) -> Iterator[tuple[int, str]]:
    """Yield (line, text) for every comment token and every docstring."""
    source = path.read_text(encoding="utf-8")
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            yield tok.start[0], tok.string
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                first = body[0].value
                for offset, line in enumerate(first.value.splitlines()):
                    yield first.lineno + offset, line


def shipped_files() -> list[Path]:
    files = sorted((ROOT / "src" / "feedhelm_mcp").rglob("*.py"))
    files += sorted((ROOT / "scripts").glob("*.py"))
    return files


PLANTED = [
    "Phase 5 guard",
    "see phase 8",
    "plan 06-15",
    "OQ1-A",
    "Assumption A5",
    "A5 (owner-verify)",
    "REL-02 says",
    "SETUP-04",
    "owner-verify",
    "owner's live notes",
]
ALLOWED = [
    "a phase of the moon",
    "version 0.1.0",
    "HTTP 400-ish",
    "dated 2026-11-20",
    "account owner",
    "the owner of the account",
    "code 190",
]


@pytest.mark.parametrize("text", PLANTED)
def test_self_test_matches_planted(text: str) -> None:
    assert PLANNING_REF.search(text)


@pytest.mark.parametrize("text", ALLOWED)
def test_self_test_allows_normal_text(text: str) -> None:
    assert not PLANNING_REF.search(text)


@pytest.mark.parametrize("path", shipped_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_planning_references(path: Path) -> None:
    hits = [line for line, text in collect(path) if PLANNING_REF.search(text)]
    rel = path.relative_to(ROOT).as_posix()
    assert not hits, "\n".join(f"{rel}:{line}: planning reference" for line in hits)

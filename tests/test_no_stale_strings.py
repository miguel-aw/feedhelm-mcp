"""Regression guard: no user-facing text may claim writes or scheduling are missing or come later."""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from feedhelm_mcp.i18n.catalog import MESSAGES

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "feedhelm_mcp"

STALE = re.compile(
    r"do(es)? not exist yet|comes? in a later version|come later version|ainda n[ãa]o existem"
    r"|vers[õo]es futuras|vers[ãa]o futura|chegam? depois|not enforced yet|later step",
    re.IGNORECASE,
)
ALLOWED = ("not published yet", "not yet confirmed live", "ainda não confirmado")


def stale_scope() -> Iterator[tuple[str, str]]:
    for key, entry in MESSAGES.items():
        for lang in ("en", "pt-BR"):
            yield f"catalog:{key}:{lang}", entry[lang]  # type: ignore[literal-required]
    yield ".env.example", (ROOT / ".env.example").read_text(encoding="utf-8")
    for doc in ("README.md", "README.pt-BR.md", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md"):
        yield doc, (ROOT / doc).read_text(encoding="utf-8")
    for md in sorted((ROOT / "docs").rglob("*.md")):
        yield str(md.relative_to(ROOT)), md.read_text(encoding="utf-8")
    for path in sorted(PKG.rglob("*.py")):
        doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8")))
        if doc:
            yield f"docstring:{path.relative_to(ROOT)}", doc


@pytest.mark.parametrize("label,text", list(stale_scope()), ids=lambda v: v if len(v) < 80 else "")
def test_no_stale_wording(label: str, text: str) -> None:
    match = STALE.search(text)
    assert match is None, f"{label}: stale wording {match and match.group(0)!r}"


def test_regex_catches_planted_stale_sentences() -> None:
    planted = (
        "The write tools do not exist yet.",
        "Scheduling comes in a later version.",
        "As ferramentas ainda não existem.",
        "Chega em versões futuras",
        "A publicação agendada chega depois.",
        "Not enforced yet",
    )
    assert all(STALE.search(text) for text in planted)


def test_regex_allows_honest_unverified_labels() -> None:
    assert not any(STALE.search(text) for text in ALLOWED)
    assert not STALE.search("Built, but not tried on a real account yet (experimental)")

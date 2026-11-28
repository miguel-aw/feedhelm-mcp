"""EN and pt-BR docs must stay structurally in sync."""

import pytest

from tests.docs_support import (
    ROOT,
    comparable_fence,
    fences,
    headings,
    links,
    map_target,
    pairs,
    tracked,
)

FOUND, ORPHANS = pairs(tracked())
EN_LINK_SWITCH = ("README.pt-BR.md", "README.md")


PLACEHOLDERS = {"CAMINHO/ABSOLUTO/PARA": "ABSOLUTE/PATH/TO"}


def _norm(body: str) -> str:
    out = comparable_fence(body)
    for pt, en in PLACEHOLDERS.items():
        out = out.replace(pt, en)
    return out


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_no_orphans() -> None:
    assert ORPHANS == []


def _require_pairs() -> None:
    if not FOUND:
        pytest.skip("no docs/en and docs/pt-BR pairs exist yet")


@pytest.mark.parametrize("pair", FOUND or [("", "")], ids=lambda p: p[0] or "none")
def test_same_sections(pair: tuple[str, str]) -> None:
    _require_pairs()
    en, pt = _read(pair[0]), _read(pair[1])
    assert len(headings(en)) == len(headings(pt))


@pytest.mark.parametrize("pair", FOUND or [("", "")], ids=lambda p: p[0] or "none")
def test_same_code_blocks(pair: tuple[str, str]) -> None:
    _require_pairs()
    en, pt = _read(pair[0]), _read(pair[1])
    assert [(lang, _norm(b)) for lang, b in fences(en)] == [(lang, _norm(b)) for lang, b in fences(pt)]


def _targets(text: str, mapped: bool) -> set[str]:
    out = set()
    for path, _anchor in links(text):
        if path in EN_LINK_SWITCH or not path:
            continue
        out.add(map_target(path) if mapped else path)
    return out


@pytest.mark.parametrize("pair", FOUND or [("", "")], ids=lambda p: p[0] or "none")
def test_same_link_targets(pair: tuple[str, str]) -> None:
    _require_pairs()
    en, pt = _read(pair[0]), _read(pair[1])
    assert _targets(en, True) == _targets(pt, False)

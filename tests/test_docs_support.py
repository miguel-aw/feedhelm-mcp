"""Unit tests for the markdown helpers in docs_support."""

from tests.docs_support import (
    anchors,
    comparable_fence,
    fences,
    github_slug,
    headings,
    links,
    pairs,
    personal_problems,
)


def test_slug_cases() -> None:
    assert github_slug("Conectar ao Claude") == "conectar-ao-claude"
    assert github_slug("What Meta does NOT allow") == "what-meta-does-not-allow"
    assert github_slug("Instalação") == "instalação"


def test_duplicate_heading_anchors() -> None:
    assert anchors("## A\n\n## A\n\n## A\n") == {"a", "a-1", "a-2"}


def test_headings_ignore_fences() -> None:
    text = "## One\n\n```bash\n## not a heading\n```\n\n## Two\n\n### Sub\n"
    assert headings(text) == ["One", "Two"]


def test_links_ignore_code() -> None:
    text = "See [a](docs/en/a.md#x) and `[b](nope.md)`.\n\n```md\n[c](nope2.md)\n```\n"
    assert links(text) == [("docs/en/a.md", "x")]


def test_fences_and_comparable() -> None:
    text = "```bash\n# note\nls\n```\n"
    assert fences(text) == [("bash", "# note\nls\n")]
    assert comparable_fence("# note\nls\n") == "ls"


def test_personal_planted() -> None:
    home = "/" + "Users" + "/" + "jdoe" + "/x"
    mail = "jdoe" + "@" + "gmail.com"
    ident = "1" * 16
    handle = "see " + "@" + "someone_real here"
    assert "home-path" in personal_problems(home)
    assert "email" in personal_problems(mail)
    assert "long-id" in personal_problems(ident)
    assert "handle" in personal_problems(handle)


def test_personal_allowed() -> None:
    ok = "/Users/you/x user@example.com <app_id> @<ig_handle> id 123456"
    assert personal_problems(ok) == []


def test_pairs_and_orphans() -> None:
    files = ["docs/en/a.md", "docs/pt-BR/a.md", "docs/en/b.md", "README.md", "README.pt-BR.md"]
    found, orphans = pairs(files)
    assert ("docs/en/a.md", "docs/pt-BR/a.md") in found
    assert ("README.md", "README.pt-BR.md") in found
    assert orphans == ["docs/en/b.md"]

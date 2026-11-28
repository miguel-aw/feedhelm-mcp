"""Links in published markdown resolve offline: files, anchors, https and allowlisted hosts."""

from urllib.parse import urlparse

import pytest

from tests.docs_support import ALLOWED_HOSTS, ROOT, anchors, links, published_docs, tracked

DOCS = published_docs()
TRACKED = set(tracked())


def _rel(path) -> str:
    return path.relative_to(ROOT).as_posix()


@pytest.mark.parametrize("doc", DOCS, ids=_rel)
def test_links_resolve(doc) -> None:
    text = doc.read_text(encoding="utf-8")
    for target, anchor in links(text):
        if target.startswith(("http://", "https://")):
            parsed = urlparse(target)
            assert parsed.scheme == "https", f"{_rel(doc)}: non-https link {target}"
            assert parsed.hostname in ALLOWED_HOSTS, f"{_rel(doc)}: host not allowed {target}"
            continue
        if target.startswith("mailto:"):
            continue
        if not target:
            assert anchor in anchors(text), f"{_rel(doc)}: missing anchor #{anchor}"
            continue
        resolved = (doc.parent / target).resolve()
        rel = resolved.relative_to(ROOT).as_posix()
        assert rel in TRACKED, f"{_rel(doc)}: link to untracked {target}"
        if anchor and rel.endswith(".md"):
            assert anchor in anchors(resolved.read_text(encoding="utf-8")), (
                f"{_rel(doc)}: missing anchor {target}#{anchor}"
            )

"""Published markdown carries no personal data."""

import pytest

from tests.docs_support import ROOT, personal_problems, published_docs

DOCS = published_docs()


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_personal_data(doc) -> None:
    assert personal_problems(doc.read_text(encoding="utf-8")) == []

"""format_size: small files are never shown as 0 MB."""

import pytest

from feedhelm_mcp.publish.sizes import format_size


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 bytes"),
        (512, "512 bytes"),
        (4096, "4.0 KB"),
        (300 * 1024, "300.0 KB"),
        (1024**2 - 1, "1024.0 KB"),
        (1024**2, "1.0 MB"),
        (int(2.5 * 1024**2), "2.5 MB"),
    ],
)
def test_format_size(size: int, text: str) -> None:
    assert format_size(size) == text

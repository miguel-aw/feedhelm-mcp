"""format_size: a file size in plain words for previews (pure, no I/O)."""

from typing import Final

KB: Final = 1024
MB: Final = 1024**2


def format_size(size: int) -> str:
    """Bytes as 'N bytes' under 1 KB, 'N.N KB' under 1 MB, otherwise 'N.N MB' (never a misleading 0 MB)."""
    if size < KB:
        return f"{size} bytes"
    if size < MB:
        return f"{size / KB:.1f} KB"
    return f"{size / MB:.1f} MB"

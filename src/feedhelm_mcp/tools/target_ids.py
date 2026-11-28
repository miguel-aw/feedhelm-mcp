"""Plain id fields that tell the person which comment, post or thread a write would touch.

Pure and local: ids the tool already holds, never a new Graph call, never remote free text.
Only digit-only ids (comment, media) are accepted, so nothing a stranger wrote can ride along.
"""

import re
from typing import Final

_NUMERIC: Final = re.compile(r"^\d{1,32}$")


def numeric_id(value: object) -> str | None:
    """The id when it is digits only (at most 32), else None."""
    return value if isinstance(value, str) and _NUMERIC.match(value) else None


def target_fields(**ids: object) -> dict[str, str]:
    """The given ids as preview fields; a missing or non-numeric id is left out."""
    return {name: clean for name, value in ids.items() if (clean := numeric_id(value)) is not None}

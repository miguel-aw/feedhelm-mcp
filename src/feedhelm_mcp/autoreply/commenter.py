"""A stable, hashed key for a commenter: what audit lines and the person's lists use instead of a name.

The key is `ck_` plus 16 hex digits of a salted sha256 of the lowercase username. It identifies the
same commenter across posts without writing the name anywhere outside the local inbox.
"""

import hashlib
import re
from typing import Final

from feedhelm_mcp.autoreply.screens import safe_username

PREFIX: Final = "ck_"
_HEX: Final = 16
_SALT: Final = "feedhelm/commenter/v1:"
_KEY: Final = re.compile(r"ck_[0-9a-f]{16}")


def commenter_key(username_key: str | None) -> str | None:
    """The key for a username, or None when the name is not strictly plain."""
    plain = safe_username(username_key)
    if plain is None:
        return None
    return PREFIX + hashlib.sha256((_SALT + plain).encode()).hexdigest()[:_HEX]


def entry_key(entry: str) -> str | None:
    """A key from what the person typed: a username (an at sign in front is fine) or a `ck_` key."""
    cleaned = entry.strip().removeprefix("@").strip()
    if _KEY.fullmatch(cleaned):
        return cleaned
    return commenter_key(cleaned)

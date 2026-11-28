"""Is the `keyring` package importable here? Picks the right "no token" message when it is not."""

import importlib.util
from typing import Final

TOKEN_MISSING: Final = "fix.token_missing"  # noqa: S105
TOKEN_MISSING_NO_KEYRING: Final = "fix.token_missing_no_keyring"  # noqa: S105


def keyring_importable() -> bool:
    return importlib.util.find_spec("keyring") is not None


def token_missing_key(*, keyring_ok: bool) -> str:
    return TOKEN_MISSING if keyring_ok else TOKEN_MISSING_NO_KEYRING

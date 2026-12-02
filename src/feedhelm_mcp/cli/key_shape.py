"""Shape check for the two R2 keys, so a pasted "Token value" is caught before anything is saved.

Pure logic: it never prints, slices or returns the value, only a reason code.
"""

import re
from typing import Final

from feedhelm_mcp.credentials.provider import SecretName

EXPECTED_HEX_LENGTH: Final[dict[SecretName, int]] = {"s3_access_key_id": 32, "s3_secret_access_key": 64}
TOKEN_PREFIXES: Final = ("cfat_", "cfut_", "cfk_")
TOKEN_LIKE: Final = re.compile(r"[A-Za-z0-9_-]{40}")


def key_shape_problem(name: SecretName, value: str) -> str | None:
    """None when the value fits an R2 key; else "looks_like_token" or "bad_shape"."""
    expected = EXPECTED_HEX_LENGTH.get(name)
    if expected is None:
        return None
    if len(value) == expected and re.fullmatch(r"[0-9a-fA-F]+", value):
        return None
    if value.startswith(TOKEN_PREFIXES) or TOKEN_LIKE.fullmatch(value):
        return "looks_like_token"
    return "bad_shape"

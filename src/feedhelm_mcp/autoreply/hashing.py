"""The reply hash: one function shared by the inbox row, the sender and the guard binding."""

import hashlib


def reply_hash(text: str) -> str:
    """sha256 of the exact reply text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

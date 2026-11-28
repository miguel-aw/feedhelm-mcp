"""Pure text screens: decide whether a comment may ever reach the rules.

Comment text is untrusted. These functions reduce it to a small, tested surface using only
linear, unnested patterns on a hard window, and return enums, never text. False positives
(an innocent comment skipped) are the safe side; false negatives are bugs.
"""

import re
import unicodedata
from typing import Final

from feedhelm_mcp.autoreply.model import SCREEN_WINDOW, SkipReason
from feedhelm_mcp.engage.identity import Sender, is_own
from feedhelm_mcp.graph.untrusted import strip_controls

_INVISIBLE: Final = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD],
)
# NFKC leaves the ideographic full stop alone; treat it as the dot it is used as.
_DOT_LOOKALIKES: Final = {0x3002: ".", 0xFF61: "."}
_SPACES: Final = re.compile(r"\s+")
_USERNAME: Final = re.compile(r"[A-Za-z0-9._]{1,30}")
_SCHEME: Final = re.compile(r"(?:https?|ftp)\b|://|\bwww\b")
_HOST: Final = re.compile(r"[a-z0-9-]{1,63}\.[a-z]{2,24}")
_DOT_WORD: Final = re.compile(
    r"[(\[{]\s*(?:dot|\.)\s*[)\]}]|\bdot\s+(?:com|net|org|io|co|me|ly|app|xyz|info|br|uk|de|ru|link|site|online)\b"
)


def normalize(text: str) -> str:
    """NFKC, strip controls and invisible characters, collapse space, casefold, cut to the window."""
    cleaned = strip_controls(text[: SCREEN_WINDOW * 2])
    folded = unicodedata.normalize("NFKC", cleaned).translate(_INVISIBLE).translate(_DOT_LOOKALIKES)
    return _SPACES.sub(" ", folded).strip().casefold()[:SCREEN_WINDOW]


def has_mention(normalized: str) -> bool:
    return "@" in normalized


def has_link(normalized: str) -> bool:
    return bool(_SCHEME.search(normalized) or _HOST.search(normalized) or _DOT_WORD.search(normalized))


def is_non_text(text: str | None) -> bool:
    return text is None or not normalize(text)


def safe_username(username: str | None) -> str | None:
    """The commenter's name in its lowercase key form, or None when it is not strictly plain."""
    if username is None:
        return None
    # A name that needed control stripping is not plain: reject it rather than clean it.
    if strip_controls(username) != username:
        return None
    return username.casefold() if _USERNAME.fullmatch(username) else None


def is_own_comment(username: str | None, own_username: str | None) -> bool:
    """Fail closed: undecidable counts as own."""
    if username is None or own_username is None:
        return True
    return is_own(Sender(id=None, username=username), frozenset(), own_username) is not False


def screen(
    *,
    text: str | None,
    username: str | None,
    hidden: bool,
    is_live_media: bool,
    own_username: str | None,
    commented_at: float,
    now: float,
    max_age_seconds: float,
) -> SkipReason | None:
    """The first reason this comment must not be answered automatically, or None."""
    if is_own_comment(username, own_username):
        return SkipReason.OWN
    if hidden:
        return SkipReason.HIDDEN
    if is_live_media:
        return SkipReason.LIVE
    if now - commented_at > max_age_seconds:
        return SkipReason.TOO_OLD
    if text is None:
        return SkipReason.NO_TEXT
    normalized = normalize(text)
    if not normalized:
        return SkipReason.NO_TEXT
    if has_link(normalized):
        return SkipReason.HAS_LINK
    if has_mention(normalized):
        return SkipReason.HAS_MENTION
    return None

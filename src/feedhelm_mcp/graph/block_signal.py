"""Which Graph errors mean "Meta may have restricted this account". Pure: no I/O, no logging.

A block-style answer is different from a normal failure (a bad id, a missing permission): the right
reaction is to stop sending anything for a while, not to try again. The kinds below come from the
error table in errors.py; the message check catches the plain-words variants Meta uses for the
same thing ("action blocked", "temporarily blocked").
"""

from typing import Final

from feedhelm_mcp.graph.errors import ErrorKind, GraphError

REASON_ACCOUNT_LOCKED: Final = "account_locked"
REASON_SPAM: Final = "spam_flagged"
REASON_RESTRICTED: Final = "account_restricted"
REASON_POLICY_368: Final = "policy_block"
REASON_ACTION_BLOCKED: Final = "action_blocked"

TOKEN_CODE: Final = 190
POLICY_CODE: Final = 368
# Repeated rejection of the token (code 190) looks like a bot to Meta: three in an hour stop writes.
AUTH_FAILURES_TO_HALT: Final = 3
AUTH_WINDOW_SECONDS: Final = 3600
REASON_REPEATED_AUTH: Final = "repeated_auth_failures"

_PHRASES: Final = (
    "action blocked",
    "temporarily blocked",
    "we restrict certain activity",
    "restrict certain activity",
    "this action was blocked",
)
_BY_KIND: Final[dict[ErrorKind, str]] = {
    ErrorKind.ACCOUNT_LOCKED: REASON_ACCOUNT_LOCKED,
    ErrorKind.SPAM_FLAGGED: REASON_SPAM,
    ErrorKind.ACCOUNT_RESTRICTED: REASON_RESTRICTED,
}


def block_reason(exc: BaseException) -> str | None:
    """The halt reason for a block-style Graph error, or None for any other failure."""
    if not isinstance(exc, GraphError) or exc.local:
        return None  # a refusal made here, before any request, says nothing about Meta
    if exc.kind in _BY_KIND:
        return _BY_KIND[exc.kind]
    if exc.code == POLICY_CODE:
        return REASON_POLICY_368
    text = exc.meta_message.lower()
    if any(phrase in text for phrase in _PHRASES):
        return REASON_ACTION_BLOCKED
    return None


def is_token_rejection(exc: BaseException) -> bool:
    return isinstance(exc, GraphError) and not exc.local and exc.code == TOKEN_CODE


def recent_failures(stamps: list[float], now: float) -> list[float]:
    """Keep only the failures still inside the window (oldest first)."""
    return [s for s in stamps if now - AUTH_WINDOW_SECONDS <= s <= now]

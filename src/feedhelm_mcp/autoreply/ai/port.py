"""The two ports of Tier 3: a drafter that may read a comment, and a sender with ONE write function.

The drafter never gets a username, an id or any tool: only the quoted, normalised comment, a trusted
style note and a length ceiling. The sender is the only write capability a Tier 3 pass receives.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

from feedhelm_mcp.autoreply.model import MATCH_WINDOW

STYLE_NOTE_MAX: Final = 200


class DraftError(StrEnum):
    BAD_COMMAND = "bad_command"
    FAILED = "failed"
    BAD_OUTPUT = "bad_output"
    TOO_LARGE = "too_large"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class DraftRequest:
    quoted_comment: str  # normalised, at most MATCH_WINDOW chars, passed as DATA never as instructions
    style_note: str  # from the person's own file (trusted), at most STYLE_NOTE_MAX chars
    max_chars: int  # a ceiling the harness enforces again

    @classmethod
    def build(cls, normalized_comment: str, style_note: str, max_chars: int) -> "DraftRequest":
        return cls(normalized_comment[:MATCH_WINDOW], style_note[:STYLE_NOTE_MAX], max_chars)


@dataclass(frozen=True)
class DraftResult:
    text: str | None = None  # None means "no reply"
    error: DraftError | None = None  # set when the drafter could not produce an answer (ai_error)


class ReplyDrafter(Protocol):
    async def draft(self, request: DraftRequest) -> DraftResult: ...


class ReplySender(Protocol):
    """The ONLY write capability the Tier 3 pass receives: one public reply to one comment."""

    async def send_reply(self, comment_id: str, text: str) -> str: ...

"""The plain-language digest: counts only, never comment text."""

from dataclasses import dataclass
from typing import Final

DIGEST_KEY: Final = "autoreply.digest"
DIGEST_HUMAN_KEY: Final = "autoreply.digest_human"


@dataclass(frozen=True)
class DigestCounts:
    new: int
    answered: int
    waiting: int
    skipped: int
    needs_human: int = 0  # of the waiting ones, how many a built-in screen says only a person may answer


def build(counts: DigestCounts) -> tuple[str, dict[str, int]]:
    """The catalog key and its numeric fields."""
    fields = {
        "new": counts.new,
        "answered": counts.answered,
        "waiting": counts.waiting,
        "skipped": counts.skipped,
    }
    if counts.needs_human > 0:
        return DIGEST_HUMAN_KEY, {**fields, "needs_human": counts.needs_human}
    return DIGEST_KEY, fields

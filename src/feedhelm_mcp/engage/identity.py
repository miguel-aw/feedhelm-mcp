"""Own-account recognition and counterpart selection. Pure: never guesses."""

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Sender:
    id: str | None
    username: str | None


def is_own(sender: Sender, own_ids: frozenset[str], own_username: str | None) -> bool | None:
    """True/False when decidable from the id or the username; None when neither is present."""
    if sender.id is not None and sender.id in own_ids:
        return True
    if sender.username is not None and own_username is not None:
        if sender.username.casefold() == own_username.casefold():
            return True
    if sender.id is None and sender.username is None:
        return None
    return False


def counterpart(senders: Iterable[Sender], own_ids: frozenset[str], own_username: str | None) -> str | None:
    """The single other participant's id, or None on any ambiguity."""
    others: set[str] = set()
    for sender in senders:
        own = is_own(sender, own_ids, own_username)
        if own is None:
            return None
        if own:
            continue
        if sender.id is None:
            return None
        others.add(sender.id)
    return next(iter(others)) if len(others) == 1 else None

"""Taint clock: remembers when an untrusted-output tool last returned remote text.

A write soon after such a read is recorded in the audit log as `after_untrusted_read`. This is a
forensic signal, not proof of causality: the server cannot see whether the model acted on what it
read. It never blocks a write (in `auto` mode the person's request is the approval; `confirm`
mode is the cautious option), it only makes the sequence visible afterwards.
"""

from datetime import datetime, timedelta


class TaintClock:
    def __init__(self) -> None:
        self._last_read: datetime | None = None

    def mark_untrusted_read(self, now: datetime) -> None:
        self._last_read = now

    def recent(self, now: datetime, window_seconds: int) -> bool:
        if self._last_read is None:
            return False
        return now - self._last_read <= timedelta(seconds=window_seconds)

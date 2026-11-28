"""Fake DNS for URL checks: host -> addresses, no sockets, never real DNS."""

from collections.abc import Mapping


class FakeResolver:
    def __init__(self, table: Mapping[str, list[str]] | None = None, *, boom: bool = False) -> None:
        self.table = dict(table or {})
        self.boom = boom
        self.asked: list[str] = []

    async def __call__(self, host: str) -> list[str]:
        self.asked.append(host)
        if self.boom:
            raise OSError("fake resolver failure")
        return list(self.table.get(host, []))

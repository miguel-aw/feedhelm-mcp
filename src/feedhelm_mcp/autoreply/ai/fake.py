"""A drafter for tests and dry runs: scripted answers in order, and a record of what it was asked."""

from collections.abc import Sequence

from feedhelm_mcp.autoreply.ai.port import DraftError, DraftRequest, DraftResult


class ScriptedDrafter:
    def __init__(self, script: Sequence[str | DraftResult | None]) -> None:
        self._script = list(script)
        self.requests: list[DraftRequest] = []

    async def draft(self, request: DraftRequest) -> DraftResult:
        self.requests.append(request)
        if not self._script:
            return DraftResult(error=DraftError.FAILED)
        item = self._script.pop(0)
        return item if isinstance(item, DraftResult) else DraftResult(text=item)

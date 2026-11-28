"""A fake system clipboard behind the command-runner port: pbpaste/pbcopy, wl-*, xclip, PowerShell."""

from collections.abc import Sequence

from feedhelm_mcp.setup.core.ports import CommandResult


class FakeClipboard:
    def __init__(
        self,
        content: str,
        *,
        missing: frozenset[str] = frozenset(),
        failing: frozenset[str] = frozenset(),
    ) -> None:
        self.content = content
        self.calls: list[list[str]] = []
        self._missing = missing
        self._failing = failing

    def run(self, argv: Sequence[str]) -> CommandResult:
        args = list(argv)
        self.calls.append(args)
        program = args[0]
        if program in self._missing:
            return CommandResult(127, "", "not found")
        if program in self._failing:
            return CommandResult(1, "", "boom")
        text = " ".join(args)
        if program in {"pbpaste", "wl-paste"} or "-o" in args or "Get-Clipboard" in text:
            return CommandResult(0, self.content, "")
        if program in {"pbcopy", "xclip"} or "--clear" in args or "Set-Clipboard" in text:
            self.content = ""
            return CommandResult(0, "", "")
        return CommandResult(2, "", "unknown")

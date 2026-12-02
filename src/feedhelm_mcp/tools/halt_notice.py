"""The one plain sentence about a paused account, shared by server_status and the CLI."""

from typing import Final

from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.scheduling.meta_halt import HaltInfo

KEY_COOLING: Final = "halt.status_cooling"
KEY_OVER: Final = "halt.status_over"


def halt_line(info: HaltInfo | None, now: float, lang: Lang) -> str | None:
    """One plain sentence for a person, or None while nothing is paused."""
    if info is None:
        return None
    hours = info.hours_left(now)
    if hours > 0:
        return t(KEY_COOLING, lang, hours=hours)
    return t(KEY_OVER, lang)

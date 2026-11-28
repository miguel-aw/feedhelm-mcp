"""The Tier 3 gate, re-read on every pass: both opt-ins must hold and nothing may be stopped.

Opt-in one is the config capability `auto_reply_ai`; opt-in two is the typed-phrase consent row. The
mode (draft or send) is the person's second phrase. Either opt-in missing, a pause, a halt or a timed
block leaves Tier 3 completely inert: no model call, no Graph call.
"""

from pathlib import Path

from feedhelm_mcp.autoreply.killswitch import paused
from feedhelm_mcp.autoreply.state_keys import KEY_AI_MODE, KEY_AI_OPTIN_AT
from feedhelm_mcp.autoreply.status import AiMode
from feedhelm_mcp.autoreply.store import AutoreplyStore
from feedhelm_mcp.config.settings import Settings

CAPABILITY = "auto_reply_ai"


def ai_mode(
    settings: Settings, store: AutoreplyStore, state_dir: Path, *, halted: bool, blocked: bool
) -> AiMode | None:
    """ "draft" or "send" when Tier 3 may run now, else None."""
    if CAPABILITY not in settings.autoreply_capabilities:
        return None
    if store.kv_get(KEY_AI_OPTIN_AT) is None:
        return None
    if halted or blocked or paused(state_dir, store, runner_halted=halted):
        return None
    return "send" if store.kv_get(KEY_AI_MODE) == "send" else "draft"

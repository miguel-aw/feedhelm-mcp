"""Glue between the runner tick and the comment autopilot pass: builds its inputs, never raises.

Nothing happens (and nothing is created) unless the autopilot was turned on: its database is the
consent file. The pass reuses the tick's own stack: the same write guard, caps, pacer, locks, account
check and persisted halt as scheduled posts.
"""

import logging
import time
from pathlib import Path

from feedhelm_mcp.autoreply.ai.command import CommandDrafter, command_problem
from feedhelm_mcp.autoreply.ai.hook import make_ai_hook
from feedhelm_mcp.autoreply.deps import AiHook, AutoreplyDeps
from feedhelm_mcp.autoreply.paths import consent_exists, rules_path
from feedhelm_mcp.autoreply.rules_file import RulesFileReader
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
from feedhelm_mcp.autoreply.tick import PassReport, run_autoreply_pass
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.runner.account import AccountCheck, check_account
from feedhelm_mcp.runner.deps import TickDeps
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditLog
from feedhelm_mcp.setup.adapters.command_runner import SubprocessRunner

_log = logging.getLogger(__name__)


def ai_hook_for(settings: Settings) -> AiHook | None:
    """The Tier 3 step, or None unless the capability is on and the person's own program is configured.

    Nothing runs yet even then: the hook re-reads the typed-phrase consent on every pass."""
    command = settings.autoreply_ai_command
    if "auto_reply_ai" not in settings.autoreply_capabilities or command is None:
        return None
    if command_problem(command) is not None:
        return None
    return make_ai_hook(CommandDrafter(SubprocessRunner(), command))


def _build(tick: TickDeps, store: AutoreplyStore, config_dir: Path) -> AutoreplyDeps:
    stack = tick.stack
    settings = tick.settings
    audit = AuditLog(
        tick.state_dir / AUDIT_FILE_NAME,
        max_bytes=settings.audit_max_bytes,
        keep_files=settings.audit_keep_files,
        redactor=stack.safety.redactor,
        clock=stack.safety.clock,
    )
    reader = RulesFileReader(time.perf_counter)
    path = rules_path(config_dir)

    async def account() -> AccountCheck:
        return await check_account(tick)

    return AutoreplyDeps(
        settings=settings,
        store=store,
        sched=tick.store,
        guard=stack.guard,
        reader=stack.runtime.reader,
        audit=audit,
        clock=lambda: tick.clock.now().timestamp(),
        state_dir=tick.state_dir,
        ig_user_id=settings.ig_user_id or "",
        token_source=stack.token_source,
        rules_loader=lambda: reader.read(path),
        account_check=account,
        ai_hook=ai_hook_for(settings),
    )


async def run_autoreply_after_tick(tick: TickDeps, config_dir: Path) -> PassReport | None:
    """Run one pass when the feature is on. None means it is off; a failure becomes an error report."""
    if not consent_exists(tick.state_dir):
        return None
    try:
        store = AutoreplyStore.open(
            tick.state_dir, lambda: tick.clock.now().timestamp(), StoreLimits.from_settings(tick.settings)
        )
    except Exception:
        _log.warning("autoreply: the inbox could not be opened")
        return PassReport(error=True)
    try:
        return await run_autoreply_pass(_build(tick, store, config_dir))
    except Exception:
        _log.warning("autoreply pass failed")
        return PassReport(error=True)
    finally:
        store.close()

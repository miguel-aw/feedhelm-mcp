"""The Tier 3 hook the runner shell plugs into the autopilot pass (the only wiring of the model side).

Every pass re-reads both opt-ins and every stop; with either missing, or the rules file unusable, the
drafter is never asked and no Graph call is made. In draft mode no sender is built at all.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from feedhelm_mcp.autoreply.ai.gate import ai_mode
from feedhelm_mcp.autoreply.ai.harness import HarnessPolicy
from feedhelm_mcp.autoreply.ai.pass_ import AiPassConfig, run_ai_pass
from feedhelm_mcp.autoreply.ai.port import ReplyDrafter
from feedhelm_mcp.autoreply.ai.sender import AiSender
from feedhelm_mcp.autoreply.deps import AiHook, AutoreplyDeps
from feedhelm_mcp.autoreply.limits import effective_policy
from feedhelm_mcp.autoreply.model import AiReport, AutoreplyPolicy
from feedhelm_mcp.autoreply.observe import AUDIT_ORIGIN_AI, observe
from feedhelm_mcp.autoreply.rules import RuleSet
from feedhelm_mcp.runner import blocks


def _load(deps: AutoreplyDeps) -> RuleSet | None:
    if deps.rules_loader is None:
        return None
    return deps.rules_loader().rules


def _policy_from(deps: AutoreplyDeps, rules: RuleSet | None) -> HarnessPolicy | None:
    if rules is None:
        return None
    return HarnessPolicy.from_rules(deps.settings.autoreply_ai_max_chars, rules)


def _harness_source(deps: AutoreplyDeps, first: RuleSet | None) -> Callable[[], HarnessPolicy | None]:
    """The first look at the rules serves both the person's limits and the first harness check (one read);
    every later check reads the file afresh, so a rule edited meanwhile still applies."""
    used = {"first": False}

    def source() -> HarnessPolicy | None:
        if not used["first"]:
            used["first"] = True
            return _policy_from(deps, first)
        return _policy_from(deps, _load(deps))

    return source


def make_ai_hook(drafter: ReplyDrafter) -> AiHook:
    async def hook(
        deps: AutoreplyDeps, account: Callable[[], Awaitable[AutoreplyDeps | None]], may_send: bool
    ) -> AiReport:
        mode = ai_mode(
            deps.settings,
            deps.store,
            deps.state_dir,
            halted=blocks.halted(deps.sched),
            blocked=blocks.block_active(deps.sched, deps.clock()),
        )
        if mode is None:
            return AiReport(inert=True)

        def record(tool: str, payload: dict[str, Any]) -> None:
            observe(deps.audit, tool, payload, origin=AUDIT_ORIGIN_AI)

        first = _load(deps)
        sender = None
        if mode == "send" and may_send:
            working = await account()  # the own username is needed to check the thread before sending
            sender = AiSender(working) if working is not None else None
        config = AiPassConfig(
            mode=mode,
            policy=effective_policy(
                AutoreplyPolicy.from_settings(deps.settings, "ai"), None if first is None else first.limits
            ),
            max_chars=deps.settings.autoreply_ai_max_chars,
            may_send=may_send and (mode == "draft" or sender is not None),
            harness=_harness_source(deps, first),
            observe=record,
        )
        return await run_ai_pass(drafter, sender, deps.store, config, deps.clock)

    return hook

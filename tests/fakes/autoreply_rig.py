"""The comment autopilot over fakes: tmp state, fake wall clock, respx Graph, the real WriteGuard.

Builds on the scheduling rig (same settings, runtime, guard and safety.db) and adds the inbox
store with consent already given, the fake replies edge, and crash injection around the guard.
Nothing here touches a real network, keychain, launchd or account.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import respx

from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.autoreply.guard_port import reply_hash
from feedhelm_mcp.autoreply.killswitch import KEY_ENABLED_AT
from feedhelm_mcp.autoreply.model import InboxRow, InboxState
from feedhelm_mcp.autoreply.paths import paused_flag_path
from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN, RulesFileReader, RulesFileResult
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
from feedhelm_mcp.runner.account import AccountCheck, check_account
from feedhelm_mcp.safety.audit import AUDIT_FILE_NAME, AuditLog
from feedhelm_mcp.safety.guard import ExecuteFn, PreviewFn
from feedhelm_mcp.safety.models import WriteOutcome, WriteRequest
from feedhelm_mcp.safety.wiring import GuardPort
from tests.fakes.engage_graph import ReplyThread, reply_thread
from tests.fakes.schedule_rig import ScheduleRig, schedule_rig

OWN = "grace_own"
COMMENT = "18000000100"
REPLY = "Thank you so much!"


class Crash(BaseException):
    """A simulated process death: not an Exception, so no handler in the code under test may absorb it."""


class CrashingGuard:
    """Wraps a guard and dies before the call or after it returns (the POST has happened)."""

    def __init__(self, inner: GuardPort, when: str) -> None:
        self._inner = inner
        self._when = when

    async def run(
        self,
        req: WriteRequest,
        *,
        preview: PreviewFn,
        execute: ExecuteFn,
        dry_run: bool,
        confirm_token: str | None,
        idempotency_key: str | None,
    ) -> WriteOutcome:
        if self._when == "before":
            raise Crash
        await self._inner.run(
            req,
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        raise Crash


_PROBE = {"t": 0.0}


def _fast_probe() -> float:
    _PROBE["t"] += 0.0001
    return _PROBE["t"]


@dataclass
class AutoreplyRig:
    base: ScheduleRig
    store: AutoreplyStore
    deps: AutoreplyDeps
    router: respx.MockRouter
    rules_path: Path
    reader: RulesFileReader

    def write_rules(self, text: str = RULES_TEMPLATE_EN) -> None:
        self.rules_path.write_text(text, encoding="utf-8")

    def rules(self) -> RulesFileResult:
        return self.reader.read(self.rules_path)

    async def account(self) -> AccountCheck:
        return await check_account(self.base.deps)

    @property
    def state_dir(self) -> Path:
        return self.base.state_dir

    @property
    def now(self) -> float:
        return self.base.wall.now().timestamp()

    def advance(self, seconds: float) -> None:
        self.base.wall.advance(seconds)

    def wall_now(self) -> datetime:
        return self.base.wall.now()

    def thread(self, comment_id: str = COMMENT, own: str = OWN) -> ReplyThread:
        return reply_thread(self.router, comment_id, own, self.base.wall.now)

    def matched(
        self,
        comment_id: str = COMMENT,
        *,
        text: str = REPLY,
        username_key: str | None = "fan_one",
        age_seconds: float = 600.0,
    ) -> InboxRow:
        """A comment already triaged to `matched` with `text` as its stored reply hash."""
        self.store.ingest(
            comment_id=comment_id,
            media_id="17920000001",
            ig_user_id=self.deps.ig_user_id,
            username_key=username_key,
            text="thanks a lot",
            commented_at=self.now - age_seconds,
        )
        assert self.store.set_matched(comment_id, "thanks", reply_hash(text), text)
        row = self.store.get(comment_id)
        assert row is not None
        return row

    def second_store(self) -> AutoreplyStore:
        """Another connection to the same database (a second process)."""
        return AutoreplyStore.open(
            self.state_dir, self.deps.clock, StoreLimits.from_settings(self.base.settings)
        )

    def pause_flag(self) -> Path:
        return paused_flag_path(self.state_dir)

    def audit_lines(self) -> list[dict[str, Any]]:
        path = self.state_dir / AUDIT_FILE_NAME
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def with_guard(self, guard: GuardPort) -> AutoreplyDeps:
        return replace(self.deps, guard=guard)

    def state_of(self, comment_id: str = COMMENT) -> InboxState:
        row = self.store.get(comment_id)
        assert row is not None
        return row.state


@asynccontextmanager
async def autoreply_rig(
    tmp_path: Path, canary: str, router: respx.MockRouter, **overrides: Any
) -> AsyncIterator[AutoreplyRig]:
    settings_overrides: dict[str, Any] = {"write_capabilities": ["comments"], **overrides}
    async with schedule_rig(tmp_path, canary, **settings_overrides) as base:

        def clock() -> float:
            return base.wall.now().timestamp()

        store = AutoreplyStore.open(base.state_dir, clock, StoreLimits.from_settings(base.settings))
        store.kv_set(KEY_ENABLED_AT, str(clock()))  # consent is given: the kill switch is open
        audit = AuditLog(
            base.state_dir / AUDIT_FILE_NAME,
            max_bytes=base.settings.audit_max_bytes,
            keep_files=base.settings.audit_keep_files,
            redactor=base.stack.safety.redactor,
            clock=base.stack.safety.clock,
        )
        rules_path = tmp_path / "autoreply-rules.toml"
        rules_path.write_text(RULES_TEMPLATE_EN, encoding="utf-8")
        reader = RulesFileReader(_fast_probe)
        deps = AutoreplyDeps(
            settings=base.settings,
            store=store,
            sched=base.store,
            guard=base.stack.guard,
            reader=base.rt.reader,
            audit=audit,
            clock=clock,
            state_dir=base.state_dir,
            ig_user_id=base.settings.ig_user_id or "",
            own_username=OWN,
            rules_sha="abc123def456",
            token_source="env",
            rules_loader=lambda: reader.read(rules_path),
        )
        rig = AutoreplyRig(base, store, deps, router, rules_path, reader)
        rig.deps = replace(rig.deps, account_check=rig.account)
        yield rig
        store.close()

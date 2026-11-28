"""One composition of the publish stack, shared by `serve` and the scheduled runner.

It builds the Graph runtime, the safety context, the write guard, the publish dependencies and the
local-file ports from loaded settings and a credential provider. It never imports the MCP SDK, so
a runner process built on it does not load the SDK or touch stdout.
"""

import importlib.util
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import anyio

from feedhelm_mcp.autoreply import lifecycle
from feedhelm_mcp.autoreply.paths import consent_exists
from feedhelm_mcp.autoreply.status import health
from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.config.settings import LoadedSettings, Settings
from feedhelm_mcp.credentials.provider import TokenLookup
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.publish.bucket import BucketConfig, SecretSource, load_bucket_config
from feedhelm_mcp.publish.deps import PublishDeps
from feedhelm_mcp.publish.file_ports import FilePorts, build_cleanup
from feedhelm_mcp.publish.jobs import LazyPublishJobs
from feedhelm_mcp.publish.object_store import Boto3ObjectStore, ObjectStore
from feedhelm_mcp.publish.urls import system_resolver
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.context import SafetyContext, build_safety_context
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.wiring import LazyGuard, build_guard
from feedhelm_mcp.scheduling.status import RunnerStatus
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.setup.adapters.runner_probe import probe_runner_status
from feedhelm_mcp.tools.comment_inbox import InboxDeps
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.schedule_run import ScheduleDeps


class CredentialPort(SecretSource, Protocol):
    """What composition needs from a credential provider (CredentialProvider satisfies it)."""

    def get_token(self) -> TokenLookup | None: ...


@dataclass(frozen=True)
class PublishStack:
    runtime: ReadRuntime
    safety: SafetyContext
    guard: LazyGuard
    deps: PublishDeps
    file_ports: FilePorts
    token_source: str | None


def build_file_ports(provider: CredentialPort, settings: Settings) -> FilePorts:
    """Bucket values and the object store for local-file Reels. boto3 loads on first real use only."""
    cache: dict[str, ObjectStore] = {}

    def store(config: BucketConfig) -> ObjectStore:
        if "store" not in cache:
            cache["store"] = Boto3ObjectStore(config, settings)
        return cache["store"]

    return FilePorts(
        load_bucket=lambda: load_bucket_config(provider),
        store_factory=store,
        extra_installed=lambda: importlib.util.find_spec("boto3") is not None,
        home=Path.home,
    )


def compose_publish(
    loaded: LoadedSettings,
    provider: CredentialPort,
    redactor: Redactor,
    *,
    lock_wait_seconds: float | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
) -> PublishStack:
    lookup = provider.get_token()
    token_source = lookup.source if lookup is not None else None
    runtime = ReadRuntime(
        loaded.settings,
        lookup.value if lookup is not None else None,
        redactor,
        resolve_language(loaded.settings.language),
        token_source=token_source,
    )
    safety = build_safety_context(loaded.settings, redactor, SystemWallClock())
    guard = build_guard(
        loaded.settings,
        safety,
        reader_factory=runtime.reader,
        writer_factory=runtime.writer,
        lock_wait_seconds=lock_wait_seconds,
        sleep=sleep,
        monotonic=monotonic,
    )
    file_ports = build_file_ports(provider, loaded.settings)
    deps = PublishDeps(
        jobs=LazyPublishJobs(lambda: safety.state_dir, safety.clock),
        clock=safety.clock,
        monotonic=monotonic,
        sleep=sleep,
        resolver=system_resolver(),
        cleanup=build_cleanup(file_ports),
    )
    return PublishStack(runtime, safety, guard, deps, file_ports, token_source)


def build_schedule_deps(stack: PublishStack, *, platform: str = sys.platform) -> ScheduleDeps:
    """What the schedule tools need from this computer. Nothing is opened until a tool runs."""
    state, clock = stack.safety.state_dir, stack.safety.clock
    cache: dict[str, ScheduleStore] = {}

    def store() -> ScheduleStore:
        if "store" not in cache:
            cache["store"] = ScheduleStore(open_db(state / SAFETY_DB_NAME), clock)
        return cache["store"]

    return ScheduleDeps(
        store=store,
        runner_status=lambda: probe_runner_status(state, clock, platform),
        taint_probe=lambda: stack.safety.taint.recent(
            clock.now(), stack.runtime.settings.taint_window_seconds
        ),
        clock=clock,
        state_dir=state,
    )


def build_autoreply_tool_deps(stack: PublishStack) -> InboxDeps:
    """Where the comment inbox tools look for the inbox. Nothing is opened until a tool runs."""
    return InboxDeps(
        state_dir=stack.safety.state_dir,
        clock=stack.safety.clock,
        limits=StoreLimits.from_settings(stack.runtime.settings),
    )


def build_autoreply_line(
    *,
    state_dir: Path,
    config_dir: Path,
    settings: Settings,
    clock: Callable[[], float],
    runner_status: Callable[[], RunnerStatus],
    lang: Lang,
) -> Callable[[], Awaitable[str | None]]:
    """The one plain line server_status shows about the autopilot, or None while it was never turned on."""

    async def line() -> str | None:
        if not consent_exists(state_dir):
            return None
        helper = await anyio.to_thread.run_sync(runner_status)
        rules, ids = lifecycle.read_rules(config_dir)
        status = lifecycle.read_status(
            state_dir,
            clock,
            StoreLimits.from_settings(settings),
            runner_halted=helper.halted_reason is not None,
            rules=rules,
            rule_ids=ids,
            helper_installed=helper.platform_supported and helper.installed,
            poll_interval_seconds=settings.autoreply_poll_minutes * 60,
            ai_capability="auto_reply_ai" in settings.autoreply_capabilities,
        )
        if status is None:
            return None
        now = clock()
        minutes = 0 if status.last_poll_at is None else max(0, int((now - status.last_poll_at) // 60))
        return t(
            health(status, now),
            lang,
            answered=status.counts.answered,
            waiting=status.counts.waiting,
            minutes=minutes,
            ids=", ".join(status.rule_ids) or "-",
            mode=status.ai,
        )

    return line

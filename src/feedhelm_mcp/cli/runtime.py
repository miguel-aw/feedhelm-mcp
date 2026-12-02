"""Shared CLI plumbing: settings, language, credentials and a Graph session.

CLOCK, SLEEP and NOW are module attributes read at call time so tests can replace them
and never really wait.
"""

import argparse
import asyncio
import importlib.util
import os
import sys
import time
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import SecretStr

from feedhelm_mcp.autoreply import lifecycle
from feedhelm_mcp.autoreply.paths import consent_exists
from feedhelm_mcp.autoreply.status import AutoreplyStatus
from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import LoadedSettings, load_settings
from feedhelm_mcp.credentials.provider import CredentialProvider
from feedhelm_mcp.graph.client import GraphClient, graph_session
from feedhelm_mcp.i18n.catalog import Lang
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.publish.bucket import is_r2_dev_url, load_bucket_config
from feedhelm_mcp.redact.logging import setup_logging
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.scope_cache import write_scope_cache
from feedhelm_mcp.scheduling.status import RunnerStatus
from feedhelm_mcp.scheduling.timeparse import zone_from_localtime_target
from feedhelm_mcp.services.account import VerifyReport, run_verify
from feedhelm_mcp.services.doctor import DoctorInputs, DoctorReport, run_doctor
from feedhelm_mcp.services.halt_report import read_halt
from feedhelm_mcp.setup.adapters.environment import RealEnvironment
from feedhelm_mcp.setup.adapters.runner_probe import probe_runner_status
from feedhelm_mcp.tools.halt_notice import halt_line

CLOCK = time.monotonic
SLEEP = asyncio.sleep


def NOW() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class CliContext:
    loaded: LoadedSettings
    lang: Lang
    provider: CredentialProvider


def load_cli_context(args: argparse.Namespace, redactor: Redactor) -> CliContext:
    """Raises ConfigError on invalid settings (callers print a safe message)."""
    overrides = {
        "graph_version": getattr(args, "graph_version", None),
        "language": getattr(args, "lang", None),
    }
    loaded = load_settings(
        config_file=getattr(args, "config", None),
        env_file=getattr(args, "env_file", None),
        overrides={k: v for k, v in overrides.items() if v is not None},
    )
    setup_logging(redactor, level=loaded.settings.log_level)
    lang = resolve_language(loaded.settings.language)
    provider = CredentialProvider(redactor, env_file=loaded.env_file)
    return CliContext(loaded=loaded, lang=lang, provider=provider)


def open_graph(
    ctx: CliContext, redactor: Redactor, token: SecretStr | None
) -> AbstractAsyncContextManager[GraphClient]:
    return graph_session(ctx.loaded.settings, token, redactor, clock=CLOCK, sleep=SLEEP)


async def verify_with(ctx: CliContext, redactor: Redactor) -> VerifyReport:
    """One token inspection and one account read with the person's saved credentials."""
    token = ctx.provider.get_secret("access_token")
    secret = ctx.provider.get_secret("app_secret")
    async with open_graph(ctx, redactor, token.value if token else None) as client:
        report = await run_verify(
            client if token is not None else None,
            ctx.loaded.settings,
            app_secret=secret.value if secret is not None else None,
            token_source=token.source if token is not None else None,
            now=NOW(),
        )
    if report.scopes:  # permission NAMES only; the tool path reads this, it never calls debug_token
        write_scope_cache(state_dir(), report.scopes, NOW().timestamp())
    return report


def halt_notice(lang: Lang) -> str | None:
    """The plain line about a paused account, or None while nothing is paused (local read only)."""
    clock = SystemWallClock()
    return halt_line(read_halt(state_dir(), clock), clock.now().timestamp(), lang)


def autoreply_status_for(loaded: LoadedSettings, runner: RunnerStatus) -> AutoreplyStatus | None:
    """The autopilot's health from local facts (its database, the rules file, the helper probe)."""
    settings = loaded.settings
    clock = SystemWallClock()
    rules, ids = lifecycle.read_rules(loaded.config_file.parent)
    return lifecycle.read_status(
        state_dir(),
        lambda: clock.now().timestamp(),
        StoreLimits.from_settings(settings),
        runner_halted=runner.halted_reason is not None,
        rules=rules,
        rule_ids=ids,
        helper_installed=runner.platform_supported and runner.installed,
        poll_interval_seconds=settings.autoreply_poll_minutes * 60,
        ai_capability="auto_reply_ai" in settings.autoreply_capabilities,
    )


def _local_zone() -> str | None:
    """The computer's own zone name from its localtime link (None when it cannot be told)."""
    target = RealEnvironment().localtime_target
    return zone_from_localtime_target(target) if target else None


async def doctor_with(ctx: CliContext, redactor: Redactor) -> DoctorReport:
    """The doctor checklist (at most three paced calls) with the person's saved credentials."""
    token = ctx.provider.get_secret("access_token")
    secret = ctx.provider.get_secret("app_secret")
    presence = ctx.provider.presence("access_token")
    env_file = ctx.loaded.env_file
    mode = os.stat(env_file).st_mode if env_file is not None and ctx.loaded.env_file_found else None
    bucket_status, bucket_config = load_bucket_config(ctx.provider)
    base_is_r2_dev = bucket_config is not None and is_r2_dev_url(bucket_config)
    runner_status = None
    if "publish" in ctx.loaded.settings.write_capabilities:  # no launchctl call unless scheduling can matter
        runner_status = await asyncio.to_thread(
            probe_runner_status, state_dir(), SystemWallClock(), sys.platform
        )
    autoreply_status = None
    if consent_exists(state_dir()):  # nothing is built, opened or probed while the feature was never on
        if runner_status is None:
            runner_status = await asyncio.to_thread(
                probe_runner_status, state_dir(), SystemWallClock(), sys.platform
            )
        autoreply_status = autoreply_status_for(ctx.loaded, runner_status)
    inputs = DoctorInputs(
        loaded=ctx.loaded,
        token=token,
        app_secret=secret,
        token_presence=presence,
        keyring_status=ctx.provider.keyring_status,
        env_file_mode=mode,
        is_windows=sys.platform == "win32",
        now=NOW(),
        bucket_status=bucket_status,
        s3_extra_installed=importlib.util.find_spec("boto3") is not None,
        base_is_r2_dev=base_is_r2_dev,
        runner_status=runner_status,
        autoreply_status=autoreply_status,
        meta_halt=read_halt(state_dir(), SystemWallClock()),
        local_zone=_local_zone(),
    )
    async with open_graph(ctx, redactor, token.value if token else None) as client:
        report = await run_doctor(inputs, client if token is not None else None)
    if report.granted_scopes:
        write_scope_cache(state_dir(), report.granted_scopes, NOW().timestamp())
    return report

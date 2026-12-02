"""Composition root for `serve`.

Order matters: logging is configured before settings, credentials or any SDK object
exist (the SDK must find our redacting handler already installed), the token is read
last so it is registered for redaction before the server is built.
"""

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path

from feedhelm_mcp import __version__
from feedhelm_mcp.compose import (
    build_autoreply_line,
    build_autoreply_tool_deps,
    build_schedule_deps,
    compose_publish,
)
from feedhelm_mcp.config.settings import ConfigError, load_settings
from feedhelm_mcp.credentials.provider import CredentialProvider
from feedhelm_mcp.mcp_server import build_server, run_stdio
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.logging import setup_logging
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.services.halt_report import read_halt
from feedhelm_mcp.tools.errors import make_error_text
from feedhelm_mcp.tools.halt_notice import halt_line
from feedhelm_mcp.tools.registry import build_read_specs
from feedhelm_mcp.tools.schedule_list import runner_line
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.writes import build_write_specs

_log = logging.getLogger(__name__)

EXIT_CONFIG_ERROR = 2


def run_serve(
    redactor: Redactor,
    *,
    config_file: Path | None = None,
    env_file: Path | None = None,
    overrides: Mapping[str, object] | None = None,
    extra_specs: Sequence[ToolSpec] = (),
) -> int:
    setup_logging(redactor)
    try:
        loaded = load_settings(config_file=config_file, env_file=env_file, overrides=overrides)
    except ConfigError as exc:
        _log.error("%s", safe_message(exc, redactor))
        return EXIT_CONFIG_ERROR
    setup_logging(redactor, level=loaded.settings.log_level)

    provider = CredentialProvider(redactor, env_file=loaded.env_file)
    stack = compose_publish(loaded, provider, redactor)
    runtime, guard = stack.runtime, stack.guard
    token_source = stack.token_source
    schedule_deps = build_schedule_deps(stack)
    write_specs = build_write_specs(
        runtime,
        guard,
        loaded.settings,
        publish_deps=stack.deps,
        file_ports=stack.file_ports,
        schedule_deps=schedule_deps,
        autoreply_deps=build_autoreply_tool_deps(stack),
    )
    specs = build_read_specs(
        runtime,
        loaded,
        __version__,
        extra=[*write_specs, *extra_specs],
        safety=stack.safety,
        scheduler_line=lambda: runner_line(schedule_deps, loaded.settings, runtime.lang),
        halt_notice=lambda: halt_line(
            read_halt(stack.safety.state_dir, stack.safety.clock),
            stack.safety.clock.now().timestamp(),
            runtime.lang,
        ),
        autoreply_line=build_autoreply_line(
            state_dir=stack.safety.state_dir,
            config_dir=loaded.config_file.parent,
            settings=loaded.settings,
            clock=lambda: stack.safety.clock.now().timestamp(),
            runner_status=schedule_deps.runner_status,
            lang=runtime.lang,
        ),
    )
    server = build_server(
        specs,
        redactor,
        __version__,
        lifespan=runtime.session,
        error_text=make_error_text(runtime.lang, loaded.settings.graph_host),
    )
    _log.info("starting stdio server (token source: %s)", token_source or "none")
    run_stdio(server)
    return 0

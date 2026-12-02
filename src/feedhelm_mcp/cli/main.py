"""argparse CLI. `serve` owns its event loop (the SDK runs anyio itself); every other
command is async and runs through asyncio.run. No flag ever accepts a token."""

import argparse
import asyncio
import logging
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from types import TracebackType

from feedhelm_mcp import __version__
from feedhelm_mcp.cli.approvals import add_approvals_parsers, cmd_approvals, cmd_approve
from feedhelm_mcp.cli.audit import add_audit_parser, cmd_audit
from feedhelm_mcp.cli.autoreply import add_autoreply_parser, cmd_autoreply
from feedhelm_mcp.cli.credentials import SECRET_NAMES, cmd_credentials_set
from feedhelm_mcp.cli.doctor import cmd_doctor
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.cli.rehearsal import cmd_credentials_rehearse
from feedhelm_mcp.cli.runner import (
    add_runner_parser,
    cmd_runner_install,
    cmd_runner_resume,
    cmd_runner_status,
    cmd_runner_tick,
    cmd_runner_uninstall,
)
from feedhelm_mcp.cli.setup import add_setup_parser, cmd_setup
from feedhelm_mcp.cli.verify import cmd_verify
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.logging import setup_logging
from feedhelm_mcp.redact.redactor import Redactor

_log = logging.getLogger(__name__)

PROG = "feedhelm"
EXIT_USAGE = 2
EXIT_ERROR = 1
TERMINAL_HINT = (
    "feedhelm: starting the MCP server on stdio (an AI app should launch this; stop with Ctrl+C; "
    "see feedhelm --help) / servidor MCP iniciando em stdio (um app de IA deve iniciar isto; "
    "pare com Ctrl+C; veja feedhelm --help)"
)

type ExcHook = Callable[[type[BaseException], BaseException, TracebackType | None], None]


def _add_common_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, default=None, help="path to config.toml")
    parser.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
    parser.add_argument("--graph-version", default=None, help="Graph API version, for example v27.0")
    parser.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG, description="Unofficial MCP server for the Instagram Graph API."
    )
    sub = parser.add_subparsers(dest="command", required=False)
    sub.add_parser("version", help="print the version")
    serve = sub.add_parser("serve", help="run the MCP server over stdio")
    serve.add_argument("--config", type=Path, default=None, help="path to config.toml")
    serve.add_argument("--env-file", type=Path, default=None, help="path to a .env file")
    serve.add_argument("--graph-version", default=None, help="Graph API version, for example v27.0")
    serve.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default=None)
    verify = sub.add_parser("verify", help="check your access token and account")
    _add_common_flags(verify)
    doctor = sub.add_parser("doctor", help="check your setup and get fixes")
    _add_common_flags(doctor)
    add_setup_parser(sub)
    add_audit_parser(sub)
    add_runner_parser(sub)
    add_autoreply_parser(sub)
    add_approvals_parsers(sub)
    credentials = sub.add_parser(
        "credentials", help="save or replace your access token, app secret or media bucket values"
    )
    actions = credentials.add_subparsers(dest="credentials_action", required=True)
    set_cmd = actions.add_parser("set", help="save a value at a hidden prompt (run in your own terminal)")
    set_cmd.add_argument("which", choices=sorted(SECRET_NAMES), help="what to save")
    set_cmd.add_argument(
        "--store",
        choices=["keychain", "file"],
        default=None,
        help="where to save (default: keychain if possible)",
    )
    set_cmd.add_argument(
        "--from-clipboard",
        action="store_true",
        help="read the value from the clipboard (never shown), save it, then clear the clipboard",
    )
    set_cmd.add_argument(
        "--any-provider",
        action="store_true",
        help="skip the Cloudflare R2 key shape check (32 / 64 hex characters), for other S3 providers",
    )
    set_cmd.add_argument("--config", type=Path, default=None, help="path to config.toml")
    set_cmd.add_argument("--env-file", type=Path, default=None, help="path to the .env file to use")
    set_cmd.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
    rehearse = actions.add_parser(
        "rehearse",
        help="practise the clipboard hand-off with a FAKE token (saves nothing, clears the clipboard)",
    )
    rehearse.add_argument(
        "--write-page",
        dest="page",
        nargs="?",
        const=Path(tempfile.gettempdir()) / "feedhelm-rehearsal.html",
        type=Path,
        default=None,
        help="write the practice web page (a fake token and a Copy button) and print where it is",
    )
    rehearse.add_argument("--lang", choices=["en", "pt-BR"], default=None, help="output language")
    return parser


async def cmd_version(args: argparse.Namespace, redactor: Redactor) -> int:
    emit(f"{PROG} {__version__}", redactor)
    return 0


async def main_async(args: argparse.Namespace, redactor: Redactor) -> int:
    if args.command == "version":
        return await cmd_version(args, redactor)
    if args.command == "verify":
        return await cmd_verify(args, redactor)
    if args.command == "doctor":
        return await cmd_doctor(args, redactor)
    if args.command == "setup":
        return await cmd_setup(args, redactor)
    if args.command == "audit":
        return await cmd_audit(args, redactor)
    if args.command == "runner" and args.runner_action == "tick":
        return await cmd_runner_tick(args, redactor)
    emit(f"error: unknown command {args.command!r}", redactor, err=True)
    return EXIT_USAGE


def make_excepthook(redactor: Redactor) -> ExcHook:
    def hook(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        # The redacting log handler scrubs the traceback; the terminal gets one safe line.
        _log.error("uncaught exception", exc_info=(exc_type, exc, tb))
        emit(f"error: {safe_message(exc, redactor)}", redactor, err=True)

    return hook


def main(argv: Sequence[str] | None = None) -> int:
    redactor = Redactor()
    setup_logging(redactor)
    sys.excepthook = make_excepthook(redactor)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    if args.command in (None, "serve"):  # a bare `feedhelm` is what an MCP client launches
        from feedhelm_mcp import app  # lazy: keeps `version` free of the MCP SDK

        if args.command is None and sys.stdin.isatty():
            emit(TERMINAL_HINT, redactor, err=True)
        overrides = {
            key: value
            for key, value in (
                ("graph_version", getattr(args, "graph_version", None)),
                ("log_level", getattr(args, "log_level", None)),
            )
            if value is not None
        }
        return app.run_serve(
            redactor,
            config_file=getattr(args, "config", None),
            env_file=getattr(args, "env_file", None),
            overrides=overrides,
        )
    if args.command == "approvals":
        return cmd_approvals(args, redactor)  # local and synchronous, no event loop
    if args.command == "approve":
        return cmd_approve(args, redactor)  # interactive and synchronous, no event loop
    if args.command == "runner" and args.runner_action == "status":
        return cmd_runner_status(args, redactor)  # local and synchronous, no event loop
    if args.command == "resume" or (args.command == "runner" and args.runner_action == "resume"):
        return cmd_runner_resume(args, redactor)  # interactive and synchronous, no event loop
    if args.command == "runner" and args.runner_action == "install":
        return cmd_runner_install(args, redactor)  # interactive and synchronous, no event loop
    if args.command == "runner" and args.runner_action == "uninstall":
        return cmd_runner_uninstall(args, redactor)  # interactive and synchronous, no event loop
    if args.command == "autoreply":
        return cmd_autoreply(args, redactor)  # interactive and synchronous, no event loop
    if args.command == "credentials":
        if args.credentials_action == "rehearse":
            return cmd_credentials_rehearse(args, redactor)
        return cmd_credentials_set(args, redactor)  # interactive and synchronous, no event loop
    return asyncio.run(main_async(args, redactor))


if __name__ == "__main__":
    raise SystemExit(main())

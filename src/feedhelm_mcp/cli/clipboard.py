"""Clipboard handoff for secrets: read, check, and clear the system clipboard.

The value goes from the clipboard straight into the credential store. It is never printed, sliced,
logged or put in an error. Every call uses the setup command-runner port (no new dependency, no shell).
"""

import re
from collections.abc import Sequence
from typing import Final

from feedhelm_mcp.cli.prompt import clean_secret_input
from feedhelm_mcp.credentials.provider import SecretName
from feedhelm_mcp.setup.adapters.command_runner import NOT_FOUND_CODE
from feedhelm_mcp.setup.core.ports import CommandRunner

READERS: Final[dict[str, tuple[tuple[str, ...], ...]]] = {
    "darwin": (("pbpaste",),),
    "win32": (("powershell", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"),),
    "linux": (("wl-paste", "--no-newline"), ("xclip", "-selection", "clipboard", "-o")),
}
# Clearing: the runner closes stdin, so a copy tool with empty input empties the clipboard.
CLEARERS: Final[dict[str, tuple[tuple[str, ...], ...]]] = {
    "darwin": (("pbcopy",),),
    "win32": (("powershell", "-NoProfile", "-NonInteractive", "-Command", "Set-Clipboard -Value $null"),),
    "linux": (("wl-copy", "--clear"), ("xclip", "-selection", "clipboard")),
}
# Letters beyond hex and "EAA" tokens never start like this, so no real value is rejected by mistake.
SHELL_PREFIXES: Final = (
    "feedhelm",
    "export",
    "curl",
    "wget",
    "sudo",
    "uvx",
    "brew",
    "echo",
    "$",
    "%",
    ">",
    "#",
)
DEFAULT_MAX_LENGTH: Final = 2048
MAX_LENGTH: Final[dict[SecretName, int]] = {
    "access_token": 1024,
    "app_secret": 128,
    "s3_access_key_id": 256,
    "s3_secret_access_key": 256,
}
MIN_LENGTH: Final[dict[SecretName, int]] = {"app_secret": 16, "access_token": 20, "s3_bucket": 3}
URL_OK: Final = frozenset({"s3_endpoint", "media_public_base_url"})
# A valid bucket name or a plain https address is accepted even when it contains the product name;
# anything with spaces or shell characters never matches these and goes through the checks below.
BUCKET_NAME: Final = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
PLAIN_HTTPS_URL: Final = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?")


class ClipboardUnavailable(Exception):
    """No clipboard tool worked on this machine (the message never carries clipboard content)."""

    def __init__(self) -> None:
        super().__init__("the clipboard could not be read")


class ImplausibleSecret(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"implausible clipboard value: {reason}")


def _first_working(runner: CommandRunner, options: Sequence[Sequence[str]]) -> str | None:
    for argv in options:
        result = runner.run(argv)
        if result.returncode == 0:
            return result.stdout
        if result.returncode != NOT_FOUND_CODE:
            return None
    return None


def read_clipboard(runner: CommandRunner, platform: str) -> str:
    out = _first_working(runner, READERS.get(platform, READERS["linux"]))
    if out is None:
        raise ClipboardUnavailable
    return out


def clear_clipboard(runner: CommandRunner, platform: str) -> bool:
    """True when a clearing command succeeded."""
    return _first_working(runner, CLEARERS.get(platform, CLEARERS["linux"])) is not None


def _is_plain_value(name: SecretName, cleaned: str) -> bool:
    if name == "s3_bucket":
        return BUCKET_NAME.fullmatch(cleaned) is not None
    if name in URL_OK:
        return PLAIN_HTTPS_URL.fullmatch(cleaned) is not None
    return False


def plausible_secret(name: SecretName, raw: str) -> str:
    """Return the cleaned value or raise InvalidSecretInput / ImplausibleSecret. Never echoes input."""
    cleaned = clean_secret_input(raw, min_length=MIN_LENGTH.get(name))
    if len(cleaned) > MAX_LENGTH.get(name, DEFAULT_MAX_LENGTH):
        raise ImplausibleSecret("too_long")
    if _is_plain_value(name, cleaned):
        return cleaned
    lowered = cleaned.lower()
    if any(lowered.startswith(prefix) for prefix in SHELL_PREFIXES) and name not in URL_OK:
        raise ImplausibleSecret("looks_like_command")
    if "feedhelm" in lowered or (name not in URL_OK and "://" in cleaned):
        raise ImplausibleSecret("looks_like_command")
    return cleaned

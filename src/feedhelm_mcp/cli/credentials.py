"""`credentials set`: a person-run command that saves the token or app secret from a hidden prompt.

Interactive local I/O only (no Graph call). The value is never printed, sliced or unwrapped here.
"""

import argparse
import sys
from typing import Final

from pydantic import SecretStr

from feedhelm_mcp.cli import runtime
from feedhelm_mcp.cli.clipboard import (
    ClipboardUnavailable,
    ImplausibleSecret,
    clear_clipboard,
    plausible_secret,
    read_clipboard,
)
from feedhelm_mcp.cli.key_shape import EXPECTED_HEX_LENGTH, key_shape_problem
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.cli.prompt import (
    InvalidSecretInput,
    PromptCancelled,
    PromptUnavailable,
    clean_secret_input,
    hidden_prompt,
)
from feedhelm_mcp.cli.verify import EXIT_CONFIG, EXIT_ERROR
from feedhelm_mcp.config.settings import ConfigError
from feedhelm_mcp.credentials.provider import SECRET_ENV_VARS, CredentialProvider, SecretName
from feedhelm_mcp.credentials.store import StoreTarget, default_env_file, store_secret
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.setup.adapters.command_runner import SubprocessRunner
from feedhelm_mcp.setup.core.ports import CommandRunner

SECRET_NAMES: Final[dict[str, SecretName]] = {
    "token": "access_token",
    "app-secret": "app_secret",
    "s3-access-key-id": "s3_access_key_id",
    "s3-secret-access-key": "s3_secret_access_key",
    "s3-endpoint": "s3_endpoint",
    "s3-bucket": "s3_bucket",
    "media-base-url": "media_public_base_url",
}
WHAT_KEYS: Final[dict[SecretName, str]] = {
    "access_token": "creds.what.access_token",
    "app_secret": "creds.what.app_secret",
    "s3_access_key_id": "creds.what.s3_access_key_id",
    "s3_secret_access_key": "creds.what.s3_secret_access_key",
    "s3_endpoint": "creds.what.s3_endpoint",
    "s3_bucket": "creds.what.s3_bucket",
    "media_public_base_url": "creds.what.media_public_base_url",
}
LABEL_KEYS: Final[dict[SecretName, str]] = {
    "access_token": "creds.prompt_label.access_token",
    "app_secret": "creds.prompt_label.app_secret",
    "s3_access_key_id": "creds.prompt_label.s3_access_key_id",
    "s3_secret_access_key": "creds.prompt_label.s3_secret_access_key",
    "s3_endpoint": "creds.prompt_label.s3_endpoint",
    "s3_bucket": "creds.prompt_label.s3_bucket",
    "media_public_base_url": "creds.prompt_label.media_public_base_url",
}
# A bucket name can be as short as 3 characters; it is never printed, so no redaction is needed.
SHORT_OK_MIN_LENGTH: Final = 3
SHORT_OK: Final[frozenset[SecretName]] = frozenset({"s3_bucket"})
INVALID_KEYS: Final = {
    "empty": "creds.invalid.empty",
    "whitespace": "creds.invalid.whitespace",
    "too_short": "creds.invalid.too_short",
}
CLIPBOARD_INVALID_KEYS: Final = {
    "looks_like_command": "creds.clipboard.looks_like_command",
    "too_long": "creds.clipboard.too_long",
}
SOURCE_KEYS: Final = {
    "env": "common.source.env",
    "keyring": "common.source.keyring",
    "dotenv": "common.source.dotenv",
}


def make_clipboard_runner() -> CommandRunner:
    return SubprocessRunner(timeout_seconds=10.0)


def clipboard_platform() -> str:
    return sys.platform


def _acquire_secret(args: argparse.Namespace, name: SecretName, lang: Lang, redactor: Redactor) -> str | None:
    """Return the cleaned value from the hidden prompt or the clipboard; None after a printed refusal."""
    if not bool(getattr(args, "from_clipboard", False)):
        emit(t("creds.prompt_hint", lang, what=t(WHAT_KEYS[name], lang)), redactor)
        try:
            raw = hidden_prompt(t(LABEL_KEYS[name], lang))
        except PromptUnavailable:
            emit(t("creds.no_terminal", lang), redactor, err=True)
            return None
        except PromptCancelled:
            emit(t("creds.cancelled", lang), redactor, err=True)
            return None
        redactor.register(raw)
        try:
            return clean_secret_input(raw, min_length=SHORT_OK_MIN_LENGTH if name in SHORT_OK else None)
        except InvalidSecretInput as exc:
            emit(t(INVALID_KEYS[exc.reason], lang), redactor, err=True)
            return None
    emit(t("creds.clipboard.hint", lang, what=t(WHAT_KEYS[name], lang)), redactor)
    try:
        raw = read_clipboard(make_clipboard_runner(), clipboard_platform())
    except ClipboardUnavailable:
        emit(t("creds.clipboard.unreadable", lang), redactor, err=True)
        return None
    redactor.register(raw.strip())
    try:
        return plausible_secret(name, raw)
    except InvalidSecretInput as exc:
        emit(t(INVALID_KEYS[exc.reason], lang), redactor, err=True)
    except ImplausibleSecret as exc:
        emit(t(CLIPBOARD_INVALID_KEYS[exc.reason], lang), redactor, err=True)
    emit(t("creds.clipboard.untouched", lang), redactor, err=True)
    return None


def _shape_ok(name: SecretName, cleaned: str, lang: Lang, redactor: Redactor) -> bool:
    """False after a printed refusal when an R2 key has the wrong shape. Never shows the value."""
    problem = key_shape_problem(name, cleaned)
    if problem is None:
        return True
    if problem == "looks_like_token":
        emit(t("creds.key.looks_like_token", lang), redactor, err=True)
    else:
        emit(t("creds.key.bad_shape", lang, count=EXPECTED_HEX_LENGTH[name]), redactor, err=True)
    return False


def cmd_credentials_set(args: argparse.Namespace, redactor: Redactor) -> int:
    try:
        ctx = runtime.load_cli_context(args, redactor)
    except ConfigError as exc:
        lang = resolve_language(getattr(args, "lang", None) or "auto")
        emit(t("common.config_error", lang, detail=safe_message(exc, redactor)), redactor, err=True)
        return EXIT_CONFIG
    lang = ctx.lang
    which: str = args.which
    name = SECRET_NAMES[which]
    from_clipboard = bool(getattr(args, "from_clipboard", False))
    cleaned = _acquire_secret(args, name, lang, redactor)
    if cleaned is None:
        return EXIT_ERROR
    redactor.register(cleaned)
    if not bool(getattr(args, "any_provider", False)) and not _shape_ok(name, cleaned, lang, redactor):
        if from_clipboard:
            emit(t("creds.clipboard.untouched", lang), redactor, err=True)
        return EXIT_ERROR

    env_file = args.env_file if args.env_file is not None else default_env_file(ctx.loaded)
    target: StoreTarget | None = args.store
    result = store_secret(name, SecretStr(cleaned), target=target, env_file=env_file)
    if result.target is None:
        emit(t("creds.keychain_failed", lang, which=which), redactor, err=True)
        if from_clipboard:
            emit(t("creds.clipboard.untouched", lang), redactor, err=True)
        return EXIT_ERROR
    if result.target == "keychain":
        emit(t("creds.saved.keychain", lang), redactor)
    else:
        if result.fell_back:
            emit(t("creds.fell_back", lang), redactor)
        emit(t("creds.saved.file", lang, file=result.env_file_name), redactor)

    if from_clipboard:
        cleared = clear_clipboard(make_clipboard_runner(), clipboard_platform())
        emit(t("creds.clipboard.cleared" if cleared else "creds.clipboard.clear_failed", lang), redactor)

    provider = CredentialProvider(redactor, env_file=env_file)
    presence = provider.presence(name)
    if presence.env:
        emit(t("creds.shadowed_by_env", lang, variable=SECRET_ENV_VARS[name]), redactor)
    if result.target == "file" and presence.keyring:
        emit(t("creds.shadowed_by_keychain", lang, which=which), redactor)
    active = provider.get_secret(name)
    if active is not None:
        emit(t("creds.active_source", lang, source=t(SOURCE_KEYS[active.source], lang)), redactor)
    emit(t("creds.next_verify", lang), redactor)
    return 0

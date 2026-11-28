"""Secret write path: OS keychain or an owner-only .env file. Person-run commands only.

Never imported by the MCP side. Failures are reported as statuses, never as exception text.
"""

import logging
import os
from pathlib import Path
from typing import Final, Literal

from dotenv import set_key
from pydantic import BaseModel, ConfigDict, SecretStr

from feedhelm_mcp.config.paths import ENV_FILE_NAME, config_dir
from feedhelm_mcp.config.settings import LoadedSettings
from feedhelm_mcp.credentials.provider import KEYRING_SERVICE, SECRET_ENV_VARS, SecretName

type StoreTarget = Literal["keychain", "file"]
type StoreFailure = Literal["not_installed", "no_backend", "locked", "error"]

FILE_MODE: Final = 0o600
DIR_MODE: Final = 0o700

_log = logging.getLogger(__name__)


class StoreResult(BaseModel):
    """Where the value went. target None means nothing was written."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    target: StoreTarget | None
    fell_back: bool
    failure: StoreFailure | None
    env_file_name: str | None


def default_env_file(loaded: LoadedSettings) -> Path:
    return loaded.env_file if loaded.env_file is not None else config_dir() / ENV_FILE_NAME


def _write_keychain(name: SecretName, raw: str) -> StoreFailure | None:
    try:
        import keyring
        from keyring.errors import KeyringError, KeyringLocked, NoKeyringError
    except ImportError:
        return "not_installed"
    try:
        keyring.set_password(KEYRING_SERVICE, name, raw)
    except NoKeyringError:
        return "no_backend"
    except KeyringLocked:
        return "locked"
    except KeyringError:
        return "error"
    return None


def _write_file(name: SecretName, raw: str, env_file: Path) -> None:
    env_file.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    set_key(str(env_file), SECRET_ENV_VARS[name], raw)
    # An existing file keeps its old mode, so tighten it after every write.
    os.chmod(env_file, FILE_MODE)


def store_secret(
    name: SecretName, value: SecretStr, *, target: StoreTarget | None, env_file: Path
) -> StoreResult:
    """Save to the chosen target; target None tries the keychain first, then the file."""
    raw = value.get_secret_value()
    failure: StoreFailure | None = None
    if target in (None, "keychain"):
        failure = _write_keychain(name, raw)
        if failure is None:
            _log.debug("secret stored target=keychain")
            return StoreResult(target="keychain", fell_back=False, failure=None, env_file_name=None)
        if target == "keychain":
            _log.debug("secret not stored target=keychain failure=%s", failure)
            return StoreResult(target=None, fell_back=False, failure=failure, env_file_name=None)
    _write_file(name, raw, env_file)
    _log.debug("secret stored target=file fell_back=%s failure=%s", failure is not None, failure)
    return StoreResult(
        target="file", fell_back=failure is not None, failure=failure, env_file_name=env_file.name
    )

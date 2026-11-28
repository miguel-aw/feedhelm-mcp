"""Where the config file and the .env file live.

Resolution never creates anything and never fails on a missing file, so that
`doctor` can report what was (not) found. A client-launched server often has an
unrelated working directory, so the config directory is searched before cwd.
"""

import os
from pathlib import Path

APP_DIR_NAME = "feedhelm"
CONFIG_FILE_NAME = "config.toml"
ENV_FILE_NAME = ".env"
ENV_CONFIG_VAR = "FEEDHELM_CONFIG"
ENV_ENV_FILE_VAR = "FEEDHELM_ENV_FILE"
_XDG_VAR = "XDG_CONFIG_HOME"
_XDG_STATE_VAR = "XDG_STATE_HOME"


def config_dir() -> Path:
    """`$XDG_CONFIG_HOME/feedhelm` (absolute value only), else `~/.config/feedhelm`."""
    xdg = os.environ.get(_XDG_VAR, "")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".config" / APP_DIR_NAME


def state_dir() -> Path:
    """`$XDG_STATE_HOME/feedhelm` (absolute value only), else `~/.local/state/feedhelm`.

    Holds the audit log and approval/idempotency state. Never created here.
    """
    xdg = os.environ.get(_XDG_STATE_VAR, "")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".local" / "state" / APP_DIR_NAME


def _from_env_var(name: str) -> Path | None:
    value = os.environ.get(name, "")
    return Path(value).expanduser() if value else None


def resolve_config_file(explicit: Path | None = None) -> Path:
    """Explicit path > FEEDHELM_CONFIG > config dir `config.toml`. May not exist."""
    if explicit is not None:
        return explicit.expanduser()
    return _from_env_var(ENV_CONFIG_VAR) or config_dir() / CONFIG_FILE_NAME


def resolve_env_file(explicit: Path | None = None) -> Path | None:
    """Explicit > FEEDHELM_ENV_FILE > config dir `.env` > cwd `.env` > None."""
    if explicit is not None:
        return explicit.expanduser()
    from_env = _from_env_var(ENV_ENV_FILE_VAR)
    if from_env is not None:
        return from_env
    for candidate in (config_dir() / ENV_FILE_NAME, Path.cwd() / ENV_FILE_NAME):
        if candidate.exists():
            return candidate
    return None

"""Where the comment autopilot keeps its files. Pure path math plus stats: nothing is created here."""

from pathlib import Path
from typing import Final

AUTOREPLY_DIR_NAME: Final = "autoreply"
DB_NAME: Final = f"{AUTOREPLY_DIR_NAME}.db"  # built, so it is not mistaken for a catalog key
PAUSED_FLAG_NAME: Final = "PAUSED"
PASS_LOCK_NAME: Final = "pass.lock"  # noqa: S105 - a file name, not a secret
RULES_FILE_NAME: Final = "autoreply-rules.toml"


def autoreply_dir(state_dir: Path) -> Path:
    return state_dir / AUTOREPLY_DIR_NAME


def db_path(state_dir: Path) -> Path:
    return autoreply_dir(state_dir) / DB_NAME


def paused_flag_path(state_dir: Path) -> Path:
    return autoreply_dir(state_dir) / PAUSED_FLAG_NAME


def pass_lock_path(state_dir: Path) -> Path:
    return autoreply_dir(state_dir) / PASS_LOCK_NAME


def rules_path(config_dir: Path) -> Path:
    return config_dir / RULES_FILE_NAME


def consent_exists(state_dir: Path) -> bool:
    """True when the feature was ever turned on (its database exists). A stat; creates nothing."""
    try:
        return db_path(state_dir).is_file()
    except OSError:
        return False

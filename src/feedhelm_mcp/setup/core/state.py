"""What setup already knows (non-secret) and what this run settled on. No secret value lives here."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from feedhelm_mcp.setup.core.config_toml import Value
from feedhelm_mcp.setup.core.model import StepResult


@dataclass(frozen=True)
class SetupState:
    config_path: Path
    language: str = "auto"
    approval_mode: str = "auto"
    write_capabilities: tuple[str, ...] = ()
    app_id: str | None = None
    ig_user_id: str | None = None
    timezone: str | None = None


def chosen_settings(state: SetupState, results: Sequence[StepResult]) -> dict[str, Value]:
    """The non-secret values in force after this run: what was just chosen, else what was stored."""
    fields: dict[str, object] = {}
    for result in results:
        fields.update(result.fields)
    capabilities = fields.get("write_capabilities", state.write_capabilities)
    wanted: dict[str, Value] = {
        "language": str(fields.get("language", state.language)),
        "approval_mode": str(fields.get("approval_mode", state.approval_mode)),
        "write_capabilities": tuple(capabilities) if isinstance(capabilities, tuple | list) else (),
    }
    for key, stored in (
        ("app_id", state.app_id),
        ("ig_user_id", state.ig_user_id),
        ("timezone", state.timezone),
    ):
        value = fields.get(key, stored)
        if value is not None:
            wanted[key] = str(value)
    return wanted

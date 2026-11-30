"""The MEDIA wizard step: an optional stage, offered once, that only checks and guides.

It never sees a value: it receives presence flags for the five bucket values (keyed by the
`credentials set` argument) and returns message keys. Saving the values is done by the person
(or by the assistant through the blind clipboard hand-off), never here.
"""

from collections.abc import Callable, Mapping
from typing import Final

from feedhelm_mcp.setup.core.model import Outcome, StepId, StepResult
from feedhelm_mcp.setup.core.steps_network import skipped

# The `feedhelm credentials set <name>` arguments of the five media storage values.
MEDIA_COMMANDS: Final = (
    "s3-access-key-id",
    "s3-secret-access-key",
    "s3-endpoint",
    "s3-bucket",
    "media-base-url",
)

KEY_CONFIGURED: Final = "setup.media.configured"
KEY_PARTIAL: Final = "setup.media.partial"
KEY_PARTIAL_FIX: Final = "setup.media.fix.partial"
KEY_GUIDE: Final = "setup.media.guide"
KEY_NOT_CONFIGURED: Final = "setup.media.not_configured"


def missing_commands(presence: Mapping[str, bool]) -> tuple[str, ...]:
    return tuple(name for name in MEDIA_COMMANDS if not presence.get(name, False))


def step_media(presence: Mapping[str, bool], *, assume_yes: bool, consent: Callable[[], bool]) -> StepResult:
    """Report the state of the media storage values; offer the guided stage once when none exist."""
    missing = missing_commands(presence)
    if not missing:
        return StepResult(StepId.MEDIA, Outcome.UNCHANGED, KEY_CONFIGURED)
    if len(missing) < len(MEDIA_COMMANDS):
        fields = {"missing": ", ".join(missing)}
        return StepResult(StepId.MEDIA, Outcome.NEEDS_PERSON, KEY_PARTIAL, fields, fix_key=KEY_PARTIAL_FIX)
    if assume_yes or not consent():
        return skipped(StepId.MEDIA, KEY_NOT_CONFIGURED)
    return StepResult(StepId.MEDIA, Outcome.NEEDS_PERSON, KEY_GUIDE)

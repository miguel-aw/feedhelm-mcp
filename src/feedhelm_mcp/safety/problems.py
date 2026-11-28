"""The safety layer's exception: carries a catalog key so safety/ never imports tools/ or i18n/."""

from collections.abc import Mapping


class SafetyProblem(Exception):
    def __init__(self, key: str, **fields: object) -> None:
        super().__init__(key)
        self.key = key
        self.fields: Mapping[str, object] = fields


class RefusedBeforeSend(SafetyProblem):
    """A tool decided locally, inside execute, not to send. Nothing left the machine.

    The guard recorded `started` first, so it still counts as one attempt toward the caps.
    """

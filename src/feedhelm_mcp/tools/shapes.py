"""Strict input shapes checked inside feedhelm, so a mistake gets one short plain message.

The protocol schema only says "a string, not too long". The exact rule lives here and runs before the
tool body, so before any Graph call. The message names the field and what is allowed; it never repeats
the value that was sent, so hostile text is never echoed.
"""

import functools
import re
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Final, Union, get_args, get_origin, get_type_hints

from pydantic import BaseModel

from feedhelm_mcp.tools.problems import ToolProblem

# Schema bounds: generous on purpose, they only stop huge strings. Anything longer than the strict rule
# but shorter than these reaches the plain message instead of a raw validation error.
SHORT_SCHEMA_MAX: Final = 256
LONG_SCHEMA_MAX: Final = 4096


@dataclass(frozen=True)
class Shape:
    """Marker placed in Annotated[...]: the catalog key of the plain message and the strict rule."""

    key: str
    rule: str  # full-match regex (ASCII only)

    def accepts(self, value: str) -> bool:
        return _compiled(self.rule).fullmatch(value) is not None


@functools.cache
def _compiled(rule: str) -> re.Pattern[str]:
    return re.compile(rule, re.ASCII)


def check_shapes(fn: Callable[..., Any], kwargs: dict[str, Any]) -> None:
    """Raise ToolProblem for the first argument whose value breaks its marked shape."""
    hints = _hints(fn)
    for name, value in kwargs.items():
        if name in hints:
            _walk(value, hints[name], [], name)


@functools.cache
def _hints(fn: Callable[..., Any]) -> dict[str, Any]:
    return get_type_hints(fn, include_extras=True)


def _markers(items: Any) -> list[Shape]:
    return [item for item in items if isinstance(item, Shape)]


def _walk(value: Any, annotation: Any, shapes: list[Shape], name: str) -> None:
    if value is None:
        return
    origin = get_origin(annotation)
    if origin is Annotated:
        base, *meta = get_args(annotation)
        _walk(value, base, shapes + _markers(meta), name)
    elif origin is Union or origin is types.UnionType:
        for option in get_args(annotation):
            _walk(value, option, shapes, name)
    elif origin is list and isinstance(value, list):
        for item in value:
            _walk(item, get_args(annotation)[0], [], name)
    elif isinstance(value, BaseModel):
        for field_name, info in type(value).model_fields.items():
            _walk(getattr(value, field_name), info.annotation, _markers(info.metadata), field_name)
    elif isinstance(value, str):
        for shape in shapes:
            if not shape.accepts(value):
                raise ToolProblem(shape.key, param=name)


USERNAME: Final = Shape("tool.shape.username", r"[A-Za-z0-9._]{1,30}")
ID: Final = Shape("tool.shape.id", r"[0-9]{1,32}")
CURSOR: Final = Shape("tool.shape.cursor", r"[A-Za-z0-9_=-]{1,2048}")
METRIC: Final = Shape("tool.shape.metric", r"[a-z_]{1,64}")
JOB_ID: Final = Shape("tool.shape.job_id", r"[0-9a-f]{32}")
CONFIRM_TOKEN: Final = Shape("tool.shape.confirm_token", r"[A-Za-z0-9_-]{1,64}")
IDEM_KEY: Final = Shape("tool.shape.idem_key", r"[A-Za-z0-9_-]{8,64}")
CONVERSATION_ID: Final = Shape("tool.shape.conversation_id", r"[A-Za-z0-9_-]{1,256}")

"""Pick the output language: setting, then environment, then locale, then English."""

import locale
import os
from collections.abc import Callable, Mapping
from typing import Literal

from feedhelm_mcp.i18n.catalog import Lang

_ENV_ORDER = ("LC_ALL", "LC_MESSAGES", "LANG")


def _from_code(code: str | None) -> Lang:
    if code and code.strip().lower().startswith("pt"):
        return "pt-BR"
    return "en"


def resolve_language(
    setting: Literal["auto", "en", "pt-BR"],
    environ: Mapping[str, str] | None = None,
    getlocale: Callable[[], tuple[str | None, str | None]] = locale.getlocale,
) -> Lang:
    if setting != "auto":
        return setting
    env = os.environ if environ is None else environ
    for name in _ENV_ORDER:
        value = (env.get(name) or "").strip()
        if value:
            return _from_code(value)
    first = (env.get("LANGUAGE") or "").split(":", 1)[0].strip()
    if first:
        return _from_code(first)
    try:
        code = getlocale()[0]
    except ValueError:
        return "en"
    return _from_code(code)

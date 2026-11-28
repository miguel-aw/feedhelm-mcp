"""Scrub secrets from strings and nested objects. Stdlib only, no I/O, no logging."""

import re
import urllib.parse

REDACTED = "[REDACTED]"
MIN_SECRET_LENGTH = 8

TOKEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b\d{15,16}\|[A-Za-z0-9_-]{20,}"), REDACTED),
    (re.compile(r"EAA[A-Za-z0-9]{20,}"), REDACTED),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{16,}"), rf"\1{REDACTED}"),
    (
        re.compile(r"(?i)\b((?:access_token|client_secret|app_secret|input_token)=)[^&\s\"']+"),
        rf"\1{REDACTED}",
    ),
)


def _variants(secret: str) -> set[str]:
    return {
        secret,
        urllib.parse.quote(secret),
        urllib.parse.quote(secret, safe=""),
        urllib.parse.quote_plus(secret),
    }


class Redactor:
    """Holds registered secret values; scrub() replaces them and known token shapes."""

    def __init__(self) -> None:
        self._values: set[str] = set()
        self._pattern: re.Pattern[str] | None = None

    def register(self, secret: str) -> None:
        if len(secret) < MIN_SECRET_LENGTH:
            return
        self._values |= _variants(secret)
        ordered = sorted(self._values, key=len, reverse=True)
        self._pattern = re.compile("|".join(re.escape(v) for v in ordered))

    def scrub(self, text: str) -> str:
        if self._pattern is not None:
            text = self._pattern.sub(REDACTED, text)
        for pattern, replacement in TOKEN_PATTERNS:
            text = pattern.sub(replacement, text)
        return text

    def scrub_obj(self, obj: object) -> object:
        if isinstance(obj, str):
            return self.scrub(obj)
        if isinstance(obj, dict):
            return {self.scrub_obj(k): self.scrub_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.scrub_obj(v) for v in obj]
        if isinstance(obj, tuple):
            return tuple(self.scrub_obj(v) for v in obj)
        return obj

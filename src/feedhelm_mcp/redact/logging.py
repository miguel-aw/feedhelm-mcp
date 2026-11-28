"""Redacting stderr logging. The formatter scrubs the final text, so args,
tracebacks and stack info are all covered. Nothing is ever written to stdout."""

import logging
import sys
from typing import TextIO

from feedhelm_mcp.redact.redactor import Redactor

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
QUIET_LOGGERS = ("httpx", "httpcore", "httpx2", "httpcore2")
HANDLER_NAME = "feedhelm"


class RedactingFormatter(logging.Formatter):
    def __init__(self, redactor: Redactor, fmt: str = LOG_FORMAT) -> None:
        super().__init__(fmt)
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self._redactor.scrub(super().format(record))


def setup_logging(
    redactor: Redactor, *, level: str = "INFO", stream: TextIO | None = None
) -> logging.Handler:
    numeric = logging.getLevelNamesMapping().get(level.upper())
    if numeric is None:
        raise ValueError(f"invalid log level: {level!r}")
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.set_name(HANDLER_NAME)
    handler.setFormatter(RedactingFormatter(redactor))
    root.addHandler(handler)
    root.setLevel(numeric)
    logging.captureWarnings(True)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    return handler

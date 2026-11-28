"""Redacting stderr logging: args, tracebacks, stack info, HTTP loggers, warnings."""

import io
import logging
import sys
import warnings
from collections.abc import Iterator

import pytest

from feedhelm_mcp.redact.logging import QUIET_LOGGERS, RedactingFormatter, setup_logging
from feedhelm_mcp.redact.redactor import Redactor


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    levels = {n: logging.getLogger(n).level for n in QUIET_LOGGERS}
    try:
        yield
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        for name, lvl in levels.items():
            logging.getLogger(name).setLevel(lvl)
        logging.captureWarnings(False)


@pytest.fixture
def setup(canary: str) -> tuple[Redactor, io.StringIO]:
    redactor = Redactor()
    redactor.register(canary)
    buf = io.StringIO()
    setup_logging(redactor, stream=buf)
    return redactor, buf


def test_args_are_scrubbed(setup: tuple[Redactor, io.StringIO], canary: str) -> None:
    _, buf = setup
    logging.getLogger("t").info("x %s", canary)
    out = buf.getvalue()
    assert "[REDACTED]" in out
    assert canary not in out


def test_exception_traceback_scrubbed(setup: tuple[Redactor, io.StringIO], canary: str) -> None:
    _, buf = setup
    log = logging.getLogger("t")
    try:
        raise ValueError(f"bad {canary}")
    except ValueError:
        log.exception("failed")
    out = buf.getvalue()
    assert "Traceback" in out
    assert canary not in out


def test_stack_info_scrubbed(setup: tuple[Redactor, io.StringIO], canary: str) -> None:
    _, buf = setup
    secret_local = canary
    logging.getLogger("t").warning("w %s", secret_local, stack_info=True)
    out = buf.getvalue()
    assert "Stack" in out
    assert canary not in out


def test_idempotent_and_replaces_foreign_handler(canary: str) -> None:
    root = logging.getLogger()
    foreign = logging.StreamHandler(io.StringIO())
    root.addHandler(foreign)
    redactor = Redactor()
    setup_logging(redactor, stream=io.StringIO())
    setup_logging(redactor, stream=io.StringIO())
    assert len(root.handlers) == 1
    assert foreign not in root.handlers


def test_default_stream_is_stderr_and_stdout_silent(capsys: pytest.CaptureFixture[str]) -> None:
    handler = setup_logging(Redactor())
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stderr
    logging.getLogger("t").warning("hello")
    assert capsys.readouterr().out == ""


def test_http_loggers_quiet_and_scrubbed(meta_like_canary: str) -> None:
    buf = io.StringIO()
    setup_logging(Redactor(), stream=buf)
    for name in QUIET_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING
    logging.getLogger("httpx").warning("GET https://x/?t=%s", meta_like_canary)
    assert meta_like_canary not in buf.getvalue()
    assert "[REDACTED]" in buf.getvalue()


def test_warnings_routed_and_scrubbed(setup: tuple[Redactor, io.StringIO], canary: str) -> None:
    _, buf = setup
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.warn(f"deprecated {canary}", UserWarning, stacklevel=1)
    out = buf.getvalue()
    assert "deprecated" in out
    assert canary not in out


def test_level_and_invalid_level() -> None:
    setup_logging(Redactor(), level="DEBUG", stream=io.StringIO())
    assert logging.getLogger().level == logging.DEBUG
    with pytest.raises(ValueError):
        setup_logging(Redactor(), level="NOPE", stream=io.StringIO())


def test_formatter_scrubs_final_text(canary: str) -> None:
    redactor = Redactor()
    redactor.register(canary)
    fmt = RedactingFormatter(redactor, "%(message)s")
    record = logging.LogRecord("n", logging.INFO, __file__, 1, "m %s", (canary,), None)
    assert fmt.format(record) == "m [REDACTED]"

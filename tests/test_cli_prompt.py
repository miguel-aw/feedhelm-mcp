"""Hidden prompt: refuses without a terminal, never echoes, cleans and validates the input."""

import getpass
import sys
import warnings

import pytest

from feedhelm_mcp.cli.prompt import (
    MIN_SECRET_INPUT_LENGTH,
    InvalidSecretInput,
    PromptCancelled,
    PromptUnavailable,
    clean_secret_input,
    hidden_prompt,
)
from feedhelm_mcp.redact.redactor import MIN_SECRET_LENGTH


class _Spy:
    def __init__(self, value: str = "x" * 12) -> None:
        self.calls = 0
        self.value = value

    def __call__(self, label: str) -> str:
        self.calls += 1
        return self.value


def test_no_terminal_refuses_before_reading():
    spy = _Spy()
    with pytest.raises(PromptUnavailable):
        hidden_prompt("label", stdin_isatty=lambda: False, read=spy)
    assert spy.calls == 0


def test_terminal_returns_the_value(canary: str):
    assert hidden_prompt("label", stdin_isatty=lambda: True, read=_Spy(canary)) == canary


def test_echo_warning_becomes_refusal_and_value_is_dropped(canary: str):
    def echoing(label: str) -> str:
        warnings.warn("echo", getpass.GetPassWarning, stacklevel=1)
        return canary

    with pytest.raises(PromptUnavailable) as exc:
        hidden_prompt("label", stdin_isatty=lambda: True, read=echoing)
    assert canary not in str(exc.value) and canary not in repr(exc.value)


@pytest.mark.parametrize("error", [EOFError, KeyboardInterrupt])
def test_cancel(error: type[BaseException]):
    def cancelled(label: str) -> str:
        raise error

    with pytest.raises(PromptCancelled):
        hidden_prompt("label", stdin_isatty=lambda: True, read=cancelled)


def test_defaults_resolve_at_call_time(monkeypatch: pytest.MonkeyPatch, canary: str):
    class FakeTty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", FakeTty())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": canary)
    assert hidden_prompt("label") == canary


def test_defaults_refuse_for_non_terminal_stdin(monkeypatch: pytest.MonkeyPatch):
    class Pipe:
        def isatty(self) -> bool:
            return False

    called = []
    monkeypatch.setattr(sys, "stdin", Pipe())
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": called.append(1) or "x")
    with pytest.raises(PromptUnavailable):
        hidden_prompt("label")
    assert called == []


def test_min_length_matches_redactor():
    assert MIN_SECRET_INPUT_LENGTH == MIN_SECRET_LENGTH == 8


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("  value12345  ", "value12345"), ('"value12345"', "value12345"), ("'value12345'", "value12345")],
)
def test_clean_strips_space_and_quotes_once(raw: str, expected: str):
    assert clean_secret_input(raw) == expected


def test_clean_strips_quotes_only_once():
    assert clean_secret_input("\"'value12345'\"") == "'value12345'"


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("abc def12345", "whitespace"),
        ("abcdef\t12345", "whitespace"),
        ("abcdef\n12345", "whitespace"),
        ("abcdef\x0012345", "whitespace"),
        ("short1", "too_short"),
    ],
)
def test_clean_rejects(raw: str, reason: str):
    with pytest.raises(InvalidSecretInput) as exc:
        clean_secret_input(raw)
    assert exc.value.reason == reason
    assert raw.strip() == "" or raw.strip() not in str(exc.value)


def test_error_text_never_contains_input(canary: str):
    with pytest.raises(InvalidSecretInput) as exc:
        clean_secret_input(canary + " x")
    assert canary not in str(exc.value) and canary not in repr(exc.value)

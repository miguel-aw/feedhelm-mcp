"""Redactor and safe_message: registered values, encoded variants, token shapes, objects."""

import secrets
import string
import urllib.parse

import pytest

from feedhelm_mcp.redact.errors import safe_message
from feedhelm_mcp.redact.redactor import MIN_SECRET_LENGTH, REDACTED, Redactor

_ALPHABET = string.ascii_letters + string.digits


def _rand(n: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(n))


def test_constants() -> None:
    assert REDACTED == "[REDACTED]"
    assert MIN_SECRET_LENGTH == 8


def test_registered_value_is_scrubbed(canary: str) -> None:
    r = Redactor()
    r.register(canary)
    assert r.scrub(f"x {canary} y") == "x [REDACTED] y"


def test_encoded_variants_are_scrubbed(canary: str) -> None:
    secret = f"{canary}/a b+c"
    r = Redactor()
    r.register(secret)
    for variant in (secret, urllib.parse.quote(secret), urllib.parse.quote_plus(secret)):
        assert r.scrub(f"u?v={variant}&z=1") == "u?v=[REDACTED]&z=1"


def test_short_secret_ignored() -> None:
    r = Redactor()
    r.register("pass")
    assert r.scrub("password") == "password"


def test_longest_first_leaves_no_fragment(canary: str) -> None:
    r = Redactor()
    r.register(canary[:12])
    r.register(canary)
    assert r.scrub(f"a {canary} b") == "a [REDACTED] b"


def test_meta_shape_without_registration(meta_like_canary: str) -> None:
    assert Redactor().scrub(f"t {meta_like_canary}") == "t [REDACTED]"


def test_bearer_shape() -> None:
    assert Redactor().scrub("Authorization: Bearer " + _rand(30)) == "Authorization: Bearer [REDACTED]"


@pytest.mark.parametrize(
    "key", ["access_token", "client_secret", "app_secret", "input_token", "ACCESS_TOKEN"]
)
def test_key_value_shape(key: str) -> None:
    out = Redactor().scrub(f"GET /x?{key}={_rand(20)}&a=1")
    assert out == f"GET /x?{key}=[REDACTED]&a=1"


def test_app_pair_shape() -> None:
    pair = "".join(secrets.choice(string.digits) for _ in range(15)) + "|" + _rand(25)
    assert Redactor().scrub(f"p {pair}") == "p [REDACTED]"


def test_prose_unchanged() -> None:
    text = "use the Authorization: Bearer header"
    assert Redactor().scrub(text) == text


def test_ordinary_sentence_unchanged(canary: str) -> None:
    r = Redactor()
    r.register(canary)
    assert r.scrub("nothing to hide here") == "nothing to hide here"


def test_scrub_obj_recurses_and_keeps_types(canary: str) -> None:
    r = Redactor()
    r.register(canary)
    original = {"k": [canary, (canary, 3)], canary: {"n": None, "b": True, "i": 7}}
    snapshot = repr(original)
    out = r.scrub_obj(original)
    assert out == {"k": [REDACTED, (REDACTED, 3)], REDACTED: {"n": None, "b": True, "i": 7}}
    assert isinstance(out, dict)
    assert isinstance(out["k"], list)
    assert isinstance(out["k"][1], tuple)
    assert repr(original) == snapshot


def test_safe_message_basic(canary: str) -> None:
    r = Redactor()
    r.register(canary)
    assert safe_message(ValueError(f"failed {canary}"), r) == "ValueError: failed [REDACTED]"


def test_safe_message_truncates_and_collapses_newlines() -> None:
    msg = safe_message(ValueError("a\nb\n" + "x" * 500), Redactor())
    assert "\n" not in msg
    assert len(msg) <= 303
    assert msg.endswith("...")
    assert safe_message(ValueError("x" * 50), Redactor(), limit=10).endswith("...")


def test_safe_message_unprintable() -> None:
    class Bad(ValueError):
        def __str__(self) -> str:
            raise RuntimeError("boom")

    assert safe_message(Bad("x"), Redactor()) == "Bad: <unprintable>"


def test_safe_message_scrubs_shapes(meta_like_canary: str) -> None:
    assert meta_like_canary not in safe_message(RuntimeError(meta_like_canary), Redactor())

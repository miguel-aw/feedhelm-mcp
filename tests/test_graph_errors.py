"""Graph error taxonomy: table rows, defensive parsing, redaction, typing."""

import pytest

from feedhelm_mcp.graph.errors import (
    HINT_KEYS,
    RULES,
    AccountLockedError,
    ErrorKind,
    GraphError,
    GraphTransportError,
    GraphUsageError,
    PermissionDeniedError,
    RateLimitedError,
    TokenInvalidError,
    TransientGraphError,
    classify,
    error_from_response,
)
from feedhelm_mcp.redact.redactor import REDACTED, Redactor
from tests.fakes.graph_fixtures import error_body, usage_headers

K = ErrorKind

TABLE: list[tuple[int, int | None, int | None, ErrorKind, str]] = [
    (400, 190, None, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 190, 458, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 190, 460, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 190, 463, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 190, 467, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 190, 492, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 190, 459, K.TOKEN_INVALID, "fix.token_checkpoint"),
    (400, 190, 464, K.TOKEN_INVALID, "fix.token_checkpoint"),
    (400, 102, None, K.TOKEN_INVALID, "fix.token_invalid"),
    (400, 200, 5258005, K.ACCOUNT_LOCKED, "fix.account_locked"),
    (400, 4, 2207051, K.SPAM_FLAGGED, "fix.spam_flagged"),
    (400, 4, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 4, 1349210, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 17, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 32, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 613, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 341, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 80002, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 9, 2207042, K.PUBLISH_LIMIT, "fix.publish_limit"),
    (400, 9004, 2207052, K.MEDIA_FETCH, "fix.media_url"),
    (400, 9004, None, K.MEDIA_FETCH, "fix.media_url"),
    (400, 1, 2207052, K.MEDIA_FETCH, "fix.media_url"),
    (400, 368, None, K.POLICY_BLOCK, "fix.policy_block"),
    (400, 25, 2207050, K.ACCOUNT_RESTRICTED, "fix.account_restricted"),
    (403, 10, None, K.PERMISSION, "fix.permission_missing"),
    (403, 3, None, K.PERMISSION, "fix.permission_missing"),
    (403, 200, None, K.PERMISSION, "fix.permission_missing"),
    (403, 250, None, K.PERMISSION, "fix.permission_missing"),
    (403, 299, None, K.PERMISSION, "fix.permission_missing"),
    (500, 1, None, K.TRANSIENT, "fix.try_later"),
    (500, 2, None, K.TRANSIENT, "fix.try_later"),
    (400, 100, None, K.INVALID_REQUEST, "fix.invalid_request"),
    (400, 100, 33, K.INVALID_REQUEST, "fix.not_found_or_no_access"),
    (400, 100, 2207999, K.INVALID_REQUEST, "fix.invalid_request"),
    (400, 300, None, K.UNKNOWN, "fix.unknown"),
    (400, 9007, None, K.CONTAINER_NOT_READY, "fix.publish_not_ready"),
    (400, 9007, 2207027, K.CONTAINER_NOT_READY, "fix.publish_not_ready"),
    (400, 100, 2207027, K.CONTAINER_NOT_READY, "fix.publish_not_ready"),
    (400, 100, 2207008, K.CONTAINER_GONE, "fix.publish_container_gone"),
    (400, 100, 2207020, K.CONTAINER_GONE, "fix.publish_container_expired"),
    (400, 100, 2207026, K.MEDIA_INVALID, "fix.publish_video_format"),
    (400, 352, None, K.MEDIA_INVALID, "fix.publish_video_format"),
    (400, 100, 2207004, K.MEDIA_INVALID, "fix.publish_image_size"),
    (400, 36000, None, K.MEDIA_INVALID, "fix.publish_image_size"),
    (400, 100, 2207005, K.MEDIA_INVALID, "fix.publish_image_format"),
    (400, 36001, None, K.MEDIA_INVALID, "fix.publish_image_format"),
    (400, 100, 2207009, K.MEDIA_INVALID, "fix.publish_image_aspect"),
    (400, 36003, None, K.MEDIA_INVALID, "fix.publish_image_aspect"),
    (400, 100, 2207010, K.INVALID_REQUEST, "fix.publish_caption"),
    (400, 100, 2207028, K.INVALID_REQUEST, "fix.publish_carousel_count"),
    (400, 100, 2207053, K.PUBLISH_FAILED, "fix.publish_upload_failed"),
    (400, 100, 2207032, K.PUBLISH_FAILED, "fix.publish_upload_failed"),
    (400, 100, 2207001, K.PUBLISH_FAILED, "fix.publish_upload_failed"),
    (400, 100, 2207057, K.INVALID_REQUEST, "fix.publish_thumb_offset"),
    (400, 100, 2207073, K.UNSUPPORTED_MEDIA_TYPE, "fix.delete_unsupported_type"),
    (400, 24, None, K.TRANSIENT, "fix.try_later"),
    (400, -1, None, K.TRANSIENT, "fix.try_later"),
    (400, -2, None, K.TRANSIENT, "fix.try_later"),
    (400, 200, 2207008, K.CONTAINER_GONE, "fix.publish_container_gone"),
    (400, 10, 2534022, K.MESSAGING_WINDOW, "fix.dm_window_closed"),
    (400, 10, 2018278, K.MESSAGING_WINDOW, "fix.dm_window_closed"),
    (400, 10, 2018065, K.MESSAGING_WINDOW, "fix.dm_window_closed"),
    (400, 551, None, K.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    (400, 551, 1545041, K.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    (400, 200, 1545041, K.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    (400, 100, 2018108, K.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    (400, 200, 2534041, K.PERMISSION, "fix.dm_access_disabled"),
    (400, 10, 2534077, K.PERMISSION, "fix.dm_link_or_2fa"),
    (400, 100, 2534014, K.INVALID_REQUEST, "fix.dm_no_user"),
    (400, 100, 2534015, K.INVALID_REQUEST, "fix.dm_invalid_message"),
    (400, 100, 2534037, K.INVALID_REQUEST, "fix.dm_thread_owned"),
    (400, 100, 2534029, K.POLICY_BLOCK, "fix.policy_block"),
    (400, 613, 2534040, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 80006, None, K.RATE_LIMITED, "fix.rate_limited"),
    (400, 613, 2018338, K.SPAM_FLAGGED, "fix.dm_spam_pattern"),
    (400, 10, None, K.PERMISSION, "fix.permission_missing"),
    (400, 250, None, K.PERMISSION, "fix.permission_missing"),
]


@pytest.mark.parametrize(("status", "code", "subcode", "kind", "hint"), TABLE)
def test_classify_table(
    status: int, code: int | None, subcode: int | None, kind: ErrorKind, hint: str
) -> None:
    assert classify(status, code, subcode) == (kind, hint)


@pytest.mark.parametrize(("status", "code", "subcode", "kind", "hint"), TABLE)
def test_error_from_response_matches_table(
    status: int, code: int | None, subcode: int | None, kind: ErrorKind, hint: str
) -> None:
    err = error_from_response(status, error_body(code, subcode), {}, Redactor())
    assert isinstance(err, GraphError)
    assert (err.kind, err.hint_key) == (kind, hint)
    assert (err.code, err.subcode, err.http_status) == (code, subcode, status)
    assert err.trace_id == "AbC123"


@pytest.mark.parametrize(
    ("status", "kind", "hint"),
    [
        (500, K.TRANSIENT, "fix.try_later"),
        (502, K.TRANSIENT, "fix.try_later"),
        (503, K.TRANSIENT, "fix.try_later"),
        (400, K.UNKNOWN, "fix.unknown"),
        (404, K.UNKNOWN, "fix.unknown"),
        (302, K.UNKNOWN, "fix.unknown"),
    ],
)
def test_http_fallback_without_code(status: int, kind: ErrorKind, hint: str) -> None:
    assert classify(status, None, None) == (kind, hint)
    err = error_from_response(status, {}, {}, Redactor())
    assert (err.kind, err.hint_key) == (kind, hint)


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        [{"error": {"code": 190}}],
        "a string",
        {"error": "text"},
        {"error": ["x"]},
        {"error": {"code": "190"}},
        {"error": {"code": True}},
        {"error": {"code": 190.0}},
        {"error": {"code": 190, "error_subcode": True}},
    ],
)
def test_malformed_bodies_fall_back_to_http_status(body: object) -> None:
    err = error_from_response(500, body, {}, Redactor())
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        inner = body["error"]
        assert isinstance(inner, dict)
        if inner.get("code") == 190 and inner.get("error_subcode") is True:
            assert err.kind is K.TOKEN_INVALID
            assert err.subcode is None
            return
    assert err.kind is K.TRANSIENT
    assert err.code is None


def test_subclass_per_kind() -> None:
    cases = {
        (190, None): TokenInvalidError,
        (200, 5258005): AccountLockedError,
        (4, None): RateLimitedError,
        (10, None): PermissionDeniedError,
        (1, None): TransientGraphError,
    }
    for (code, sub), cls in cases.items():
        err = error_from_response(400, error_body(code, sub), {}, Redactor())
        assert type(err) is cls
    plain = error_from_response(400, error_body(368), {}, Redactor())
    assert type(plain) is GraphError


def test_rate_limit_retry_after_from_buc_header() -> None:
    headers = usage_headers(buc={"1": [{"call_count": 99, "estimated_time_to_regain_access": 7}]})
    err = error_from_response(400, error_body(17), headers, Redactor())
    assert err.retry_after_minutes == 7
    other = error_from_response(400, error_body(190), headers, Redactor())
    assert other.retry_after_minutes is None


def test_message_canaries_never_leak(meta_like_canary: str, canary: str) -> None:
    redactor = Redactor()
    redactor.register(canary)
    message = f"bad token {canary} and {meta_like_canary} end"
    err = error_from_response(400, error_body(190, message=message), {}, redactor)
    assert REDACTED in err.meta_message
    for secret in (canary, meta_like_canary):
        assert secret not in err.meta_message
        assert secret not in str(err)
        assert secret not in repr(err)
        assert all(secret not in str(a) for a in err.args)


def test_message_truncated() -> None:
    err = error_from_response(400, error_body(100, message="x" * 5000), {}, Redactor())
    assert len(err.meta_message) <= 203
    assert err.meta_message.endswith("...")


def test_message_whitespace_collapsed() -> None:
    err = error_from_response(400, error_body(100, message="a\n\n  b\tc"), {}, Redactor())
    assert err.meta_message == "a b c"


def test_str_is_one_liner_without_message() -> None:
    err = error_from_response(400, error_body(190, 463, message="SECRET-TEXT-HERE"), {}, Redactor())
    assert str(err) == "graph error kind=token_invalid code=190 subcode=463 trace=AbC123"
    assert "SECRET-TEXT-HERE" not in str(err)
    assert "SECRET-TEXT-HERE" not in repr(err)


def test_support_details() -> None:
    err = error_from_response(400, error_body(190, 463, message="hidden"), {}, Redactor())
    assert err.support_details() == "code 190/463, trace AbC123"
    assert "hidden" not in err.support_details()
    no_sub = error_from_response(400, error_body(100), {}, Redactor())
    assert no_sub.support_details() == "code 100, trace AbC123"


def test_transport_error() -> None:
    err = GraphTransportError(type_name="ConnectTimeout", outcome_unknown=True)
    assert err.kind is K.TRANSIENT
    assert err.hint_key == "fix.try_later"
    assert isinstance(err, TransientGraphError)
    assert err.outcome_unknown is True
    assert "ConnectTimeout" in str(err)
    assert err.local is False


def test_usage_error_is_not_graph_error() -> None:
    assert not issubclass(GraphUsageError, GraphError)
    assert issubclass(GraphUsageError, ValueError)


def test_hint_keys_cover_rules_and_fallbacks() -> None:
    expected = {rule.hint_key for rule in RULES} | {"fix.try_later", "fix.unknown", "fix.token_missing"}
    assert HINT_KEYS == expected


def test_specific_rules_precede_general() -> None:
    def index(code: int, sub: int | None) -> int:
        return next(i for i, r in enumerate(RULES) if r.code == code and r.subcode == sub)

    assert index(4, 2207051) < index(4, None)
    assert index(200, 5258005) < next(
        i for i, r in enumerate(RULES) if isinstance(r.code, range) and 250 in r.code
    )
    assert index(190, 459) < index(190, None)


def test_tool_keys_are_accepted_and_bogus_rejected() -> None:
    from feedhelm_mcp.i18n.catalog import KEY_PATTERN

    assert KEY_PATTERN.match("tool.missing_ig_user_id")
    assert not KEY_PATTERN.match("bogus.key")


@pytest.mark.parametrize(
    "key",
    ["fix.invalid_request", "fix.not_found_or_no_access", "tool.missing_ig_user_id", "tool.unexpected"],
)
def test_new_keys_in_both_languages(key: str) -> None:
    from feedhelm_mcp.i18n.catalog import MESSAGES

    assert set(MESSAGES[key]) == {"en", "pt-BR"}
    assert all(MESSAGES[key][lang].strip() for lang in ("en", "pt-BR"))


def test_invalid_request_hints_are_known() -> None:
    from feedhelm_mcp.graph.errors import HINT_KEYS

    assert {"fix.invalid_request", "fix.not_found_or_no_access"} <= set(HINT_KEYS)


def test_lock_rule_still_wins_and_is_first() -> None:
    assert (RULES[0].code, RULES[0].subcode) == (200, 5258005)
    assert classify(400, 200, 5258005) == (K.ACCOUNT_LOCKED, "fix.account_locked")


NEW_PUBLISH_HINTS = [
    "fix.publish_not_ready",
    "fix.publish_container_gone",
    "fix.publish_container_expired",
    "fix.publish_video_format",
    "fix.publish_image_size",
    "fix.publish_image_format",
    "fix.publish_image_aspect",
    "fix.publish_caption",
    "fix.publish_carousel_count",
    "fix.publish_upload_failed",
    "fix.publish_thumb_offset",
    "fix.delete_unsupported_type",
]


@pytest.mark.parametrize("key", NEW_PUBLISH_HINTS)
def test_publish_hints_known_and_bilingual(key: str) -> None:
    from feedhelm_mcp.i18n.catalog import MESSAGES

    assert key in HINT_KEYS
    assert MESSAGES[key]["pt-BR"].strip() and MESSAGES[key]["pt-BR"] != MESSAGES[key]["en"]


def test_new_kinds_are_typed_errors() -> None:
    err = error_from_response(400, error_body(100, subcode=2207008), {}, Redactor())
    assert isinstance(err, GraphError) and err.kind is K.CONTAINER_GONE

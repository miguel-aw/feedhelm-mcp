"""Typed Graph errors and the table that classifies them. Pure: no I/O, no logging.

The core carries message KEYS only; the localized text lives in the i18n catalog.
Doc sources for the table:
  https://developers.facebook.com/docs/graph-api/guides/error-handling
  https://developers.facebook.com/docs/graph-api/overview/rate-limiting
  https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from feedhelm_mcp.graph.usage import parse_usage
from feedhelm_mcp.redact.redactor import Redactor

MAX_MESSAGE_CHARS: Final = 200

type CodeMatch = int | range | None

HINT_TRY_LATER: Final = "fix.try_later"
HINT_UNKNOWN: Final = "fix.unknown"
HINT_TOKEN_MISSING: Final = "fix.token_missing"  # noqa: S105


class ErrorKind(StrEnum):
    TOKEN_MISSING = "token_missing"  # noqa: S105
    TOKEN_INVALID = "token_invalid"  # noqa: S105
    ACCOUNT_LOCKED = "account_locked"
    PERMISSION = "permission"
    RATE_LIMITED = "rate_limited"
    SPAM_FLAGGED = "spam_flagged"
    PUBLISH_LIMIT = "publish_limit"
    MEDIA_FETCH = "media_fetch"
    POLICY_BLOCK = "policy_block"
    ACCOUNT_RESTRICTED = "account_restricted"
    INVALID_REQUEST = "invalid_request"
    TRANSIENT = "transient"
    CONTAINER_NOT_READY = "container_not_ready"
    CONTAINER_GONE = "container_gone"
    MEDIA_INVALID = "media_invalid"
    PUBLISH_FAILED = "publish_failed"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    MESSAGING_WINDOW = "messaging_window"
    RECIPIENT_UNAVAILABLE = "recipient_unavailable"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Rule:
    code: CodeMatch
    subcode: int | None
    kind: ErrorKind
    hint_key: str


# Ordered most specific first: exact (code, subcode), then subcode-only, then code-only.
RULES: Final[tuple[Rule, ...]] = (
    # 200/5258005 comes from live test notes, not Meta's public docs (unverified).
    Rule(200, 5258005, ErrorKind.ACCOUNT_LOCKED, "fix.account_locked"),
    # Messaging codes (research 2.7); exact pairs must precede the code-only 10 and 200-299 rules.
    Rule(10, 2534022, ErrorKind.MESSAGING_WINDOW, "fix.dm_window_closed"),
    Rule(10, 2018278, ErrorKind.MESSAGING_WINDOW, "fix.dm_window_closed"),
    Rule(10, 2018065, ErrorKind.MESSAGING_WINDOW, "fix.dm_window_closed"),
    Rule(551, 1545041, ErrorKind.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    Rule(200, 1545041, ErrorKind.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    Rule(200, 2534041, ErrorKind.PERMISSION, "fix.dm_access_disabled"),
    Rule(10, 2534077, ErrorKind.PERMISSION, "fix.dm_link_or_2fa"),
    Rule(100, 2534014, ErrorKind.INVALID_REQUEST, "fix.dm_no_user"),
    Rule(100, 2534015, ErrorKind.INVALID_REQUEST, "fix.dm_invalid_message"),
    Rule(100, 2534037, ErrorKind.INVALID_REQUEST, "fix.dm_thread_owned"),
    Rule(100, 2534029, ErrorKind.POLICY_BLOCK, "fix.policy_block"),
    Rule(613, 2534040, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(613, 2018338, ErrorKind.SPAM_FLAGGED, "fix.dm_spam_pattern"),
    Rule(None, 2018108, ErrorKind.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    Rule(4, 2207051, ErrorKind.SPAM_FLAGGED, "fix.spam_flagged"),
    Rule(9, 2207042, ErrorKind.PUBLISH_LIMIT, "fix.publish_limit"),
    Rule(25, 2207050, ErrorKind.ACCOUNT_RESTRICTED, "fix.account_restricted"),
    # Unverified: subcode 33 = object missing or no access (confirm live).
    Rule(100, 33, ErrorKind.INVALID_REQUEST, "fix.not_found_or_no_access"),
    Rule(190, 459, ErrorKind.TOKEN_INVALID, "fix.token_checkpoint"),
    Rule(190, 464, ErrorKind.TOKEN_INVALID, "fix.token_checkpoint"),
    Rule(None, 2207052, ErrorKind.MEDIA_FETCH, "fix.media_url"),
    # Publish subcodes are global in Meta's tables, so code None (any code).
    Rule(None, 2207027, ErrorKind.CONTAINER_NOT_READY, "fix.publish_not_ready"),
    Rule(None, 2207008, ErrorKind.CONTAINER_GONE, "fix.publish_container_gone"),
    Rule(None, 2207020, ErrorKind.CONTAINER_GONE, "fix.publish_container_expired"),
    Rule(None, 2207026, ErrorKind.MEDIA_INVALID, "fix.publish_video_format"),
    Rule(None, 2207004, ErrorKind.MEDIA_INVALID, "fix.publish_image_size"),
    Rule(None, 2207005, ErrorKind.MEDIA_INVALID, "fix.publish_image_format"),
    Rule(None, 2207009, ErrorKind.MEDIA_INVALID, "fix.publish_image_aspect"),
    Rule(None, 2207010, ErrorKind.INVALID_REQUEST, "fix.publish_caption"),
    Rule(None, 2207028, ErrorKind.INVALID_REQUEST, "fix.publish_carousel_count"),
    Rule(None, 2207053, ErrorKind.PUBLISH_FAILED, "fix.publish_upload_failed"),
    Rule(None, 2207032, ErrorKind.PUBLISH_FAILED, "fix.publish_upload_failed"),
    Rule(None, 2207001, ErrorKind.PUBLISH_FAILED, "fix.publish_upload_failed"),
    Rule(None, 2207057, ErrorKind.INVALID_REQUEST, "fix.publish_thumb_offset"),
    Rule(None, 2207073, ErrorKind.UNSUPPORTED_MEDIA_TYPE, "fix.delete_unsupported_type"),
    Rule(190, None, ErrorKind.TOKEN_INVALID, "fix.token_invalid"),
    Rule(102, None, ErrorKind.TOKEN_INVALID, "fix.token_invalid"),
    Rule(9004, None, ErrorKind.MEDIA_FETCH, "fix.media_url"),
    Rule(9007, None, ErrorKind.CONTAINER_NOT_READY, "fix.publish_not_ready"),
    Rule(352, None, ErrorKind.MEDIA_INVALID, "fix.publish_video_format"),
    Rule(36000, None, ErrorKind.MEDIA_INVALID, "fix.publish_image_size"),
    Rule(36001, None, ErrorKind.MEDIA_INVALID, "fix.publish_image_format"),
    Rule(36003, None, ErrorKind.MEDIA_INVALID, "fix.publish_image_aspect"),
    Rule(4, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(17, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(32, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(613, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(341, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(80002, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(80006, None, ErrorKind.RATE_LIMITED, "fix.rate_limited"),
    Rule(551, None, ErrorKind.RECIPIENT_UNAVAILABLE, "fix.dm_recipient_unavailable"),
    Rule(100, None, ErrorKind.INVALID_REQUEST, "fix.invalid_request"),
    Rule(368, None, ErrorKind.POLICY_BLOCK, "fix.policy_block"),
    Rule(10, None, ErrorKind.PERMISSION, "fix.permission_missing"),
    Rule(3, None, ErrorKind.PERMISSION, "fix.permission_missing"),
    Rule(range(200, 300), None, ErrorKind.PERMISSION, "fix.permission_missing"),
    Rule(1, None, ErrorKind.TRANSIENT, HINT_TRY_LATER),
    Rule(2, None, ErrorKind.TRANSIENT, HINT_TRY_LATER),
    Rule(24, None, ErrorKind.TRANSIENT, HINT_TRY_LATER),
    Rule(-1, None, ErrorKind.TRANSIENT, HINT_TRY_LATER),
    Rule(-2, None, ErrorKind.TRANSIENT, HINT_TRY_LATER),
)

HINT_KEYS: Final[frozenset[str]] = frozenset(
    {rule.hint_key for rule in RULES} | {HINT_TRY_LATER, HINT_UNKNOWN, HINT_TOKEN_MISSING}
)


def _code_matches(match: CodeMatch, code: int | None) -> bool:
    if match is None:
        return True
    if code is None:
        return False
    return code in match if isinstance(match, range) else code == match


def classify(http_status: int | None, code: int | None, subcode: int | None) -> tuple[ErrorKind, str]:
    """Map (http status, code, subcode) to (kind, hint key); subcode rules win."""
    for rule in RULES:
        if rule.subcode is not None and rule.subcode != subcode:
            continue
        if rule.code is None and rule.subcode is None:
            continue
        if _code_matches(rule.code, code):
            return rule.kind, rule.hint_key
    if http_status is not None and http_status >= 500:
        return ErrorKind.TRANSIENT, HINT_TRY_LATER
    return ErrorKind.UNKNOWN, HINT_UNKNOWN


class GraphUsageError(ValueError):
    """Programming error (bad path or forbidden parameter); never retried or hinted."""


class GraphError(Exception):
    """A classified Graph failure. str() never contains the Meta message."""

    def __init__(
        self,
        *,
        kind: ErrorKind,
        hint_key: str,
        code: int | None = None,
        subcode: int | None = None,
        http_status: int | None = None,
        trace_id: str | None = None,
        retry_after_minutes: int | None = None,
        meta_message: str = "",
        local: bool = False,
    ) -> None:
        self.kind = kind
        self.hint_key = hint_key
        self.code = code
        self.subcode = subcode
        self.http_status = http_status
        self.trace_id = trace_id
        self.retry_after_minutes = retry_after_minutes
        self.meta_message = meta_message
        self.local = local
        super().__init__(f"graph error kind={kind.value} code={code} subcode={subcode} trace={trace_id}")

    def support_details(self) -> str:
        """Code and trace id the person can quote to support; never the message."""
        code = "unknown" if self.code is None else str(self.code)
        if self.subcode is not None:
            code = f"{code}/{self.subcode}"
        return f"code {code}, trace {self.trace_id or 'none'}"


class TokenInvalidError(GraphError):
    pass


class AccountLockedError(GraphError):
    pass


class RateLimitedError(GraphError):
    pass


class PermissionDeniedError(GraphError):
    pass


class TransientGraphError(GraphError):
    pass


class PublishStateError(GraphError):
    """The media container is not ready yet, or is gone."""


class PublishMediaError(GraphError):
    """Meta rejected or failed to ingest the media itself."""


class GraphTransportError(TransientGraphError):
    """Network-level failure. outcome_unknown means a write may have reached Meta."""

    def __init__(self, *, type_name: str, outcome_unknown: bool = False) -> None:
        super().__init__(kind=ErrorKind.TRANSIENT, hint_key=HINT_TRY_LATER)
        self.type_name = type_name
        self.outcome_unknown = outcome_unknown
        self.args = (f"graph transport error type={type_name}",)


KIND_CLASSES: Final[Mapping[ErrorKind, type[GraphError]]] = {
    ErrorKind.TOKEN_INVALID: TokenInvalidError,
    ErrorKind.ACCOUNT_LOCKED: AccountLockedError,
    ErrorKind.RATE_LIMITED: RateLimitedError,
    ErrorKind.PERMISSION: PermissionDeniedError,
    ErrorKind.TRANSIENT: TransientGraphError,
    ErrorKind.CONTAINER_NOT_READY: PublishStateError,
    ErrorKind.CONTAINER_GONE: PublishStateError,
    ErrorKind.MEDIA_INVALID: PublishMediaError,
    ErrorKind.PUBLISH_FAILED: PublishMediaError,
    ErrorKind.UNSUPPORTED_MEDIA_TYPE: PublishMediaError,
}


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _clean_message(raw: object, redactor: Redactor) -> str:
    if not isinstance(raw, str):
        return ""
    text = " ".join(redactor.scrub(raw).split())
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS] + "..."
    return text


def error_from_response(
    http_status: int, body: object, headers: Mapping[str, str], redactor: Redactor
) -> GraphError:
    """Build the typed error for a failed response; tolerates any body shape."""
    inner: Mapping[str, object] = {}
    if isinstance(body, dict):
        candidate = body.get("error")
        if isinstance(candidate, dict):
            inner = candidate
    code = _int_or_none(inner.get("code"))
    subcode = _int_or_none(inner.get("error_subcode"))
    trace = inner.get("fbtrace_id")
    kind, hint_key = classify(http_status, code, subcode)
    retry_after: int | None = None
    if kind is ErrorKind.RATE_LIMITED:
        snapshot = parse_usage(headers)
        retry_after = snapshot.regain_access_minutes if snapshot else None
    return KIND_CLASSES.get(kind, GraphError)(
        kind=kind,
        hint_key=hint_key,
        code=code,
        subcode=subcode,
        http_status=http_status,
        trace_id=trace if isinstance(trace, str) else None,
        retry_after_minutes=retry_after,
        meta_message=_clean_message(inner.get("message"), redactor),
    )

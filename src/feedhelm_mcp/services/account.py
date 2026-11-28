"""Account verification: inspect the token, read the account, return a token-free report.

The report carries message KEYS and plain data only; text lives in the CLI shell. It has no
field able to hold a credential. The account is read from the configured Instagram user id;
The "me" shortcut is never used: the id is already configured.
"""

from datetime import UTC, datetime
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.errors import ErrorKind, GraphError, classify
from feedhelm_mcp.graph.models import IgAccount, PublishingLimit, TokenInfo
from feedhelm_mcp.services.reader import GraphReader

ACCOUNT_FIELDS: Final = "username,media_count"
QUOTA_FIELDS: Final = "config,quota_usage"


class VerifyReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool = False
    missing: list[str] = Field(default_factory=list)
    token_source: str | None = None
    token_valid: bool | None = None
    token_type: str | None = None
    # Observed live, not in Meta docs: expires_at 0 or missing = never expires.
    never_expires: bool = False
    expires_at: datetime | None = None
    days_left: int | None = None
    data_access_expires_at: datetime | None = None
    scopes: list[str] = Field(default_factory=list)
    app_id: str | None = None
    app_id_matches: bool | None = None
    username: str | None = None
    media_count: int | None = None
    problem_kind: ErrorKind | None = None
    hint_key: str | None = None
    support_details: str | None = None
    retry_after_minutes: int | None = None

    @property
    def wait_minutes(self) -> int | None:
        """How long Meta asked the person to wait, in minutes, when it said so."""
        return self.retry_after_minutes


def _to_datetime(timestamp: int | None) -> datetime | None:
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp, tz=UTC)


def support_code(code: int | None, subcode: int | None) -> str | None:
    if code is None:
        return None
    return f"code {code}/{subcode}" if subcode is not None else f"code {code}"


def build_verify_report(
    info: TokenInfo,
    account: IgAccount | None,
    *,
    configured_app_id: str | None,
    token_source: str | None,
    now: datetime,
) -> VerifyReport:
    """Pure: combine a token inspection and the account read; `now` is an aware UTC datetime."""
    expires = _to_datetime(info.expires_at)
    never = info.expires_at in (None, 0)
    matches = None if configured_app_id is None else info.app_id == configured_app_id
    report = VerifyReport(
        token_source=token_source,
        token_valid=info.is_valid,
        token_type=info.type,
        never_expires=never,
        expires_at=expires,
        days_left=None if expires is None else int((expires - now).total_seconds() // 86400),
        data_access_expires_at=_to_datetime(info.data_access_expires_at),
        scopes=list(info.scopes),
        app_id=info.app_id,
        app_id_matches=matches,
    )
    if not info.is_valid:
        err = info.error
        kind, hint = classify(None, err.code if err else None, err.subcode if err else None)
        if kind is ErrorKind.UNKNOWN:
            kind, hint = ErrorKind.TOKEN_INVALID, "fix.token_invalid"
        report.problem_kind = kind
        report.hint_key = hint
        report.support_details = support_code(err.code, err.subcode) if err else None
    if account is not None:
        report.username = account.username
        report.media_count = account.media_count
    report.ok = bool(info.is_valid and matches is not False and account is not None)
    return report


async def read_account(client: GraphReader, ig_user_id: str) -> IgAccount:
    response = await client.get(ig_user_id, params={"fields": ACCOUNT_FIELDS}, account_key=ig_user_id)
    return IgAccount.model_validate(response.data)


async def read_publishing_limit(client: GraphReader, ig_user_id: str) -> PublishingLimit:
    response = await client.get(
        ig_user_id, "content_publishing_limit", params={"fields": QUOTA_FIELDS}, account_key=ig_user_id
    )
    return PublishingLimit.from_response(response.data)


def _problem(report: VerifyReport, err: GraphError) -> VerifyReport:
    report.ok = False
    report.problem_kind = err.kind
    report.hint_key = err.hint_key
    report.support_details = err.support_details()
    report.retry_after_minutes = err.retry_after_minutes
    return report


async def run_verify(
    client: GraphClient | None,
    settings: Settings,
    *,
    app_secret: SecretStr | None,
    token_source: str | None,
    now: datetime,
) -> VerifyReport:
    """Check config first (no network if anything is missing), then debug_token, then the account."""
    missing = [
        name
        for name, present in (
            ("access_token", client is not None),
            ("app_secret", app_secret is not None),
            ("app_id", settings.app_id is not None),
            ("ig_user_id", settings.ig_user_id is not None),
        )
        if not present
    ]
    if (
        missing
        or client is None
        or app_secret is None
        or settings.app_id is None
        or settings.ig_user_id is None
    ):
        return VerifyReport(missing=missing, token_source=token_source)

    try:
        info = await client.inspect_token(settings.app_id, app_secret)
    except GraphError as err:
        return _problem(VerifyReport(token_source=token_source), err)
    report = build_verify_report(
        info, None, configured_app_id=settings.app_id, token_source=token_source, now=now
    )
    if not info.is_valid or report.app_id_matches is False:
        return report
    try:
        account = await read_account(client, settings.ig_user_id)
    except GraphError as err:
        return _problem(report, err)
    return build_verify_report(
        info, account, configured_app_id=settings.app_id, token_source=token_source, now=now
    )

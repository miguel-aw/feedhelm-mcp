"""verify_account and get_publishing_quota: the first Meta-backed read tools.

verify_account reads the account once and reports only presence and source of the token; token
expiry and permissions stay with the person-run `feedhelm verify`. The publishing quota
always comes from Meta's answer, never from a built-in number.
"""

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.credentials.keyring_hint import keyring_importable, token_missing_key
from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.services.account import read_account, read_publishing_limit
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.errors import DEFAULT_RATE_LIMIT_MINUTES
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec

USERNAME_MAX_CHARS = 100
_SECONDS_PER_HOUR = 3600

VERIFY_DESCRIPTION = describe(
    "Checks that the server can read your Instagram account with the saved access token and shows "
    "the account name and number of posts. Does not show the token, its expiry or its permissions: "
    "for those, the person runs feedhelm verify in their own terminal.",
    untrusted=True,
)
QUOTA_DESCRIPTION = describe(
    "Shows how many posts the account may still publish in Meta's rolling window, using the live "
    "numbers Meta reports."
)


class VerifyAccountResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    missing: list[str]
    token_configured: bool
    token_source: str | None
    ig_user_id_configured: bool
    graph_version: str
    graph_host: str
    username: UntrustedText | None = None
    media_count: int | None = None
    problem: str | None = None
    support_details: str | None = None
    next_step: str
    untrusted_notice: str = UNTRUSTED_NOTICE


class PublishingQuotaResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quota_usage: int | None
    quota_total: int | None
    quota_window_hours: int | None
    remaining: int | None
    reported_by_meta: bool
    note: str | None = None


def _remaining(usage: int | None, total: int | None) -> int | None:
    if usage is None or total is None:
        return None
    return max(total - usage, 0)


def account_specs(rt: ReadRuntime) -> list[ToolSpec]:
    settings = rt.settings

    async def verify_account() -> VerifyAccountResult:
        missing = [
            name
            for name, present in (
                ("access_token", rt.token_configured),
                ("ig_user_id", settings.ig_user_id is not None),
            )
            if not present
        ]

        def result(*, ok: bool, **extra: object) -> VerifyAccountResult:
            return VerifyAccountResult.model_validate(
                {
                    "ok": ok,
                    "missing": [],
                    "token_configured": rt.token_configured,
                    "token_source": rt.token_source,
                    "ig_user_id_configured": settings.ig_user_id is not None,
                    "graph_version": settings.graph_version,
                    "graph_host": settings.graph_host,
                    "next_step": t("tool.verify_account.next_step", rt.lang),
                    **extra,
                }
            )

        if missing:
            key = (
                token_missing_key(keyring_ok=keyring_importable())
                if "access_token" in missing
                else "tool.missing_ig_user_id"
            )
            return result(ok=False, missing=missing, problem=t(key, rt.lang))
        try:
            account = await read_account(rt.client(), rt.require_ig_user_id())
        except GraphError as err:
            generic = t("tool.permission_generic", rt.lang)
            return result(
                ok=False,
                problem=t(err.hint_key, rt.lang, permission=generic, minutes=DEFAULT_RATE_LIMIT_MINUTES),
                support_details=None if err.local else err.support_details(),
            )
        return result(
            ok=True,
            username=untrusted("username", account.username, USERNAME_MAX_CHARS),
            media_count=account.media_count,
        )

    async def get_publishing_quota() -> PublishingQuotaResult:
        limit = await read_publishing_limit(rt.client(), rt.require_ig_user_id())
        reported = limit.quota_total is not None
        return PublishingQuotaResult(
            quota_usage=limit.quota_usage,
            quota_total=limit.quota_total,
            quota_window_hours=(
                None if limit.quota_duration is None else limit.quota_duration // _SECONDS_PER_HOUR
            ),
            remaining=_remaining(limit.quota_usage, limit.quota_total),
            reported_by_meta=reported,
            note=None if reported else t("tool.quota.not_reported", rt.lang),
        )

    return [
        ToolSpec(
            name="verify_account",
            title=title("Check Instagram connection"),
            description=VERIFY_DESCRIPTION,
            fn=verify_account,
            untrusted_output=True,
            permission="instagram_basic",
        ),
        ToolSpec(
            name="get_publishing_quota",
            title=title("Publishing limit"),
            description=QUOTA_DESCRIPTION,
            fn=get_publishing_quota,
            permission="instagram_content_publish",
        ),
    ]

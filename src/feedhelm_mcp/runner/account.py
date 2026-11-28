"""The once-per-tick account read: is the token good and is it still the same account?"""

from dataclasses import dataclass
from enum import StrEnum

from feedhelm_mcp.graph.errors import ErrorKind, GraphError
from feedhelm_mcp.runner.deps import TickDeps
from feedhelm_mcp.services.account import read_account


class AccountVerdict(StrEnum):
    OK = "ok"
    TOKEN_INVALID = "token_invalid"  # noqa: S105 - a label, not a secret
    LOCKED = "locked"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class AccountCheck:
    verdict: AccountVerdict
    account_id: str | None = None
    username: str | None = None
    retry_after_seconds: float | None = None


async def check_account(deps: TickDeps) -> AccountCheck:
    ig_user_id = deps.settings.ig_user_id
    if not ig_user_id:
        return AccountCheck(AccountVerdict.TOKEN_INVALID)
    try:
        account = await read_account(deps.stack.runtime.reader(), ig_user_id)
    except GraphError as exc:
        match exc.kind:
            case ErrorKind.TOKEN_INVALID | ErrorKind.TOKEN_MISSING:
                return AccountCheck(AccountVerdict.TOKEN_INVALID)
            case ErrorKind.ACCOUNT_LOCKED:
                return AccountCheck(AccountVerdict.LOCKED)
            case ErrorKind.RATE_LIMITED:
                minutes = exc.retry_after_minutes
                return AccountCheck(
                    AccountVerdict.RATE_LIMITED,
                    retry_after_seconds=None if minutes is None else minutes * 60.0,
                )
            case _:
                return AccountCheck(AccountVerdict.UNAVAILABLE)
    return AccountCheck(AccountVerdict.OK, account_id=account.id, username=account.username)

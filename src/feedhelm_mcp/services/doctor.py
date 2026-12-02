"""Doctor diagnostics: an ordered, token-free checklist.

Every check returns a CheckResult holding a status, a message KEY, and small str/int fields
(source names, ids, counts). No field can hold a secret value. The CLI shell renders the keys.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from feedhelm_mcp.autoreply.status import AutoreplyStatus, health
from feedhelm_mcp.config.settings import LATEST_KNOWN_GRAPH_VERSION, LoadedSettings, Settings
from feedhelm_mcp.credentials.keyring_hint import token_missing_key
from feedhelm_mcp.credentials.provider import KeyringStatus, SecretPresence, TokenLookup
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.errors import ErrorKind, GraphError, classify
from feedhelm_mcp.graph.models import PublishingLimit, TokenInfo
from feedhelm_mcp.graph.usage import UsageSnapshot
from feedhelm_mcp.publish.bucket import BucketStatus
from feedhelm_mcp.safety.permissions import CAPABILITY_STEMS, missing_for_capability
from feedhelm_mcp.scheduling.meta_halt import HaltInfo
from feedhelm_mcp.scheduling.status import RunnerStatus, runner_health
from feedhelm_mcp.services.account import read_account, read_publishing_limit, support_code

# Permission names: https://developers.facebook.com/docs/permissions
# Unverified: the read permission is instagram_basic under Facebook Login and
# instagram_business_basic under Instagram Login; pages_* only matter with Facebook Login.
READ_PERMISSIONS: Final = ("instagram_basic", "instagram_business_basic")
FACEBOOK_LOGIN_PERMISSIONS: Final = ("pages_read_engagement", "pages_show_list")
# (Facebook Login name, Instagram Login name, area). Research Pitfall 4: the comments, insights and
# quota/container-status read tools need these, so a missing one is a warning, not "not needed".
READ_TOOL_PERMISSIONS: Final = (
    ("instagram_manage_comments", "instagram_business_manage_comments", "comments"),
    ("instagram_manage_insights", "instagram_business_manage_insights", "insights"),
    ("instagram_content_publish", "instagram_business_content_publish", "publishing"),
    ("instagram_manage_messages", "instagram_business_manage_messages", "messages"),
)
TOKEN_EXPIRY_WARN_DAYS: Final = 14
QUOTA_WARN_RATIO: Final = 0.8
USAGE_WARN_PCT: Final = 75
LOCK_FIX_KEY: Final = "fix.account_locked"

CHECK_ORDER: Final = (
    "config_sources",
    "env_permissions",
    "access_token",
    "app_credentials",
    "ig_account_id",
    "api_version",
    "token",
    "permissions",
    "write_permissions",
    "account",
    "quota",
    "usage",
    "write_state",
    "meta_halt",
    "approval_mode",
    "media_bucket",
    "timezone",
    "scheduler",
    "autoreply",
)

_VERSION = re.compile(r"^v(\d+)\.(\d+)$")


class CheckStatus(StrEnum):
    PASS = "pass"  # noqa: S105 - status label, not a secret
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"
    INFO = "info"


class CheckResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    status: CheckStatus
    message_key: str
    fields: dict[str, str | int] = Field(default_factory=dict)
    fix_key: str | None = None
    support_details: str | None = None
    note_keys: tuple[str, ...] = ()  # extra plain lines shown under the check (catalog keys)


class DoctorReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checks: list[CheckResult]
    granted_scopes: list[str] | None = None  # permission NAMES the token holds (for the local cache)

    @property
    def exit_code(self) -> int:
        return 1 if any(c.status is CheckStatus.FAIL for c in self.checks) else 0

    @property
    def locked(self) -> bool:
        """True when a check stopped because Meta paused the developer account (code 200/5258005)."""
        return any(c.fix_key == LOCK_FIX_KEY for c in self.checks)


@dataclass(frozen=True)
class DoctorInputs:
    loaded: LoadedSettings
    token: TokenLookup | None
    app_secret: TokenLookup | None
    token_presence: SecretPresence
    keyring_status: KeyringStatus
    env_file_mode: int | None
    is_windows: bool
    now: datetime
    bucket_status: BucketStatus | None = None
    s3_extra_installed: bool = True
    base_is_r2_dev: bool = False
    runner_status: RunnerStatus | None = None
    autoreply_status: AutoreplyStatus | None = None
    meta_halt: HaltInfo | None = None  # the shared halt after a Meta block-style answer
    local_zone: str | None = None  # the machine's own zone name (None when it cannot be told)


def _result(
    check_id: str,
    status: CheckStatus,
    state: str,
    *,
    fields: dict[str, str | int] | None = None,
    fix_key: str | None = None,
    support_details: str | None = None,
) -> CheckResult:
    return CheckResult(
        id=check_id,
        status=status,
        message_key=f"doctor.{check_id}.{state}",
        fields=fields or {},
        fix_key=fix_key,
        support_details=support_details,
    )


def check_config_sources(loaded: LoadedSettings) -> CheckResult:
    fields: dict[str, str | int] = dict(loaded.field_sources)
    fields["config_file"] = loaded.config_file.name
    fields["config_file_found"] = int(loaded.config_file_found)
    fields["env_file"] = loaded.env_file.name if loaded.env_file is not None else ""
    fields["env_file_found"] = int(loaded.env_file_found)
    return _result("config_sources", CheckStatus.PASS, "pass", fields=fields)


def check_env_permissions(mode: int | None, *, is_windows: bool, file_name: str = ".env") -> CheckResult:
    if is_windows or mode is None:
        return _result("env_permissions", CheckStatus.SKIP, "skip")
    fields: dict[str, str | int] = {"file": file_name}
    if mode & 0o077:
        return _result(
            "env_permissions",
            CheckStatus.WARN,
            "warn",
            fields=fields,
            fix_key="doctor.fix.env_permissions",
        )
    return _result("env_permissions", CheckStatus.PASS, "pass", fields=fields)


def check_access_token(
    token: TokenLookup | None, presence: SecretPresence, keyring_status: KeyringStatus
) -> CheckResult:
    fields: dict[str, str | int] = {"keyring_status": keyring_status}
    if token is None:
        return _result(
            "access_token",
            CheckStatus.FAIL,
            "missing",
            fields=fields,
            fix_key=token_missing_key(keyring_ok=keyring_status != "not_installed"),
        )
    fields["source"] = token.source
    held = {"env": presence.env, "keyring": bool(presence.keyring), "dotenv": presence.dotenv}
    shadowed = [name for name, has in held.items() if has and name != token.source]
    if shadowed:
        fields["shadowed"] = ",".join(shadowed)
        return _result("access_token", CheckStatus.WARN, "shadowed", fields=fields)
    return _result("access_token", CheckStatus.PASS, "pass", fields=fields)


def check_app_credentials(app_id: str | None, app_secret: TokenLookup | None) -> CheckResult:
    if app_id is None or app_secret is None:
        missing = ",".join(
            name
            for name, ok in (("app_id", app_id is not None), ("app_secret", app_secret is not None))
            if not ok
        )
        return _result(
            "app_credentials",
            CheckStatus.FAIL,
            "missing",
            fields={"missing": missing},
            fix_key="doctor.fix.app_credentials",
        )
    return _result(
        "app_credentials",
        CheckStatus.PASS,
        "pass",
        fields={"app_id": app_id, "secret_source": app_secret.source},
    )


def check_ig_account_id(ig_user_id: str | None) -> CheckResult:
    if ig_user_id is None:
        return _result("ig_account_id", CheckStatus.FAIL, "missing", fix_key="doctor.fix.ig_user_id")
    return _result("ig_account_id", CheckStatus.PASS, "pass", fields={"ig_user_id": ig_user_id})


def _version_tuple(version: str) -> tuple[int, int] | None:
    match = _VERSION.match(version)
    return (int(match.group(1)), int(match.group(2))) if match else None


def check_api_version(requested: str, observed: str | None) -> CheckResult:
    fields: dict[str, str | int] = {"requested": requested, "latest": LATEST_KNOWN_GRAPH_VERSION}
    req = _version_tuple(requested)
    latest = _version_tuple(LATEST_KNOWN_GRAPH_VERSION)
    seen = _version_tuple(observed) if observed else None
    if observed:
        fields["observed"] = observed
    if req is not None and seen is not None and seen > req:
        return _result("api_version", CheckStatus.WARN, "upgraded", fields=fields)
    if req is not None and latest is not None:
        if req < latest:
            return _result("api_version", CheckStatus.WARN, "old", fields=fields)
        if req > latest:
            return _result("api_version", CheckStatus.PASS, "newer", fields=fields)
    return _result("api_version", CheckStatus.PASS, "pass", fields=fields)


def check_usage(snapshot: UsageSnapshot | None) -> CheckResult:
    pct = snapshot.max_pct if snapshot is not None else None
    if pct is None:
        return _result("usage", CheckStatus.SKIP, "skip")
    status = CheckStatus.WARN if pct >= USAGE_WARN_PCT else CheckStatus.PASS
    return _result("usage", status, "warn" if status is CheckStatus.WARN else "pass", fields={"percent": pct})


def check_write_state(settings: Settings | None = None) -> CheckResult:
    """Which write capabilities are on, with an honest UNVERIFIED note per capability."""
    capabilities = [] if settings is None else list(settings.write_capabilities)
    if not capabilities:
        return _result("write_state", CheckStatus.INFO, "off")
    notes = tuple(
        key
        for capability, key in (
            ("delete", "doctor.write_state.delete_unverified"),
            ("comments", "doctor.write_state.comment_toggle_unverified"),
            ("comments", "doctor.write_state.comment_moderation_unverified"),
            ("messages", "doctor.write_state.messages_unverified"),
        )
        if capability in capabilities
    )
    result = _result("write_state", CheckStatus.INFO, "on", fields={"capabilities": ",".join(capabilities)})
    return result.model_copy(update={"note_keys": notes})


def check_approval_mode(mode: Literal["auto", "confirm"]) -> CheckResult:
    return _result("approval_mode", CheckStatus.INFO, mode, fields={"mode": mode})


def check_media_bucket(
    status: BucketStatus | None = None, *, extra_installed: bool = True, base_is_r2_dev: bool = False
) -> CheckResult:
    """Bucket state without ever naming a value: missing secret names only."""
    if status is None or status.status == "not_configured":
        return _result("media_bucket", CheckStatus.SKIP, "not_configured")
    if status.status == "partial":
        return _result(
            "media_bucket",
            CheckStatus.FAIL,
            "partial",
            fields={"missing_bucket": ",".join(status.missing)},
            fix_key="doctor.fix.media_bucket_partial",
        )
    if status.status == "invalid_base_url":
        return _result(
            "media_bucket",
            CheckStatus.FAIL,
            "invalid_base_url",
            fix_key="doctor.fix.media_bucket_invalid_base_url",
        )
    if not extra_installed:
        return _result("media_bucket", CheckStatus.WARN, "s3_extra_missing", fix_key="doctor.fix.s3_extra")
    if base_is_r2_dev:
        return _result("media_bucket", CheckStatus.WARN, "r2_dev", fix_key="doctor.fix.media_bucket_r2_dev")
    return _result("media_bucket", CheckStatus.PASS, "pass")


UTC_NAMES: Final = frozenset({"UTC", "Etc/UTC", "Etc/UCT", "Etc/Zulu", "Zulu", "Universal"})


def check_timezone(settings: Settings, local_zone: str | None) -> CheckResult:
    """Pure: warn when scheduled times would be shown in UTC but the computer lives in another zone."""
    if "publish" not in settings.write_capabilities:
        return _result("timezone", CheckStatus.SKIP, "not_used")
    configured = settings.timezone
    if configured is not None and configured not in UTC_NAMES:
        return _result("timezone", CheckStatus.PASS, "pass", fields={"zone": configured})
    if local_zone is None or local_zone in UTC_NAMES:
        return _result("timezone", CheckStatus.INFO, "utc")
    return _result(
        "timezone",
        CheckStatus.WARN,
        "utc_but_local_differs",
        fields={"zone": local_zone},
        fix_key="doctor.fix.timezone",
    )


def check_meta_halt(halt: HaltInfo | None, now: datetime) -> CheckResult:
    """Is every write stopped because Meta signalled a restriction? A local fact: no Graph call."""
    if halt is None:
        return _result("meta_halt", CheckStatus.PASS, "pass")
    return _result(
        "meta_halt",
        CheckStatus.FAIL,
        "halted",
        fields={"hours": halt.hours_left(now.timestamp()), "reason": halt.reason},
        fix_key="doctor.fix.meta_halt",
    )


_SCHEDULER_WARNINGS: Final = {
    "sched.runner_not_installed": ("not_installed", "doctor.fix.scheduler_install"),
    "sched.runner_not_loaded": ("not_loaded", "doctor.fix.scheduler_login_items"),
    "sched.runner_stale": ("stale", None),
}


def check_scheduler(settings: Settings, status: RunnerStatus | None, now: datetime) -> CheckResult:
    """Will scheduled posts go out? Local facts only: no Graph call, and never a failure unless the
    helper stopped itself after an account lock."""
    if "publish" not in settings.write_capabilities or status is None:
        return _result("scheduler", CheckStatus.SKIP, "not_used")
    if not status.platform_supported:
        return _result("scheduler", CheckStatus.INFO, "not_available_here")
    health = runner_health(status, now.timestamp(), settings.runner_gap_seconds)
    if health == "sched.runner_halted":
        result = _result("scheduler", CheckStatus.FAIL, "halted", fix_key=LOCK_FIX_KEY)
        return result.model_copy(update={"note_keys": ("doctor.scheduler.resume_note",)})
    if status.installed and not status.program_exists:
        return _result(
            "scheduler", CheckStatus.WARN, "program_missing", fix_key="doctor.fix.scheduler_install"
        )
    if health == "sched.runner_ok" and status.last_tick_at is not None:
        minutes = max(0, int((now.timestamp() - status.last_tick_at) // 60))
        return _result("scheduler", CheckStatus.PASS, "pass", fields={"minutes": minutes})
    state, fix = _SCHEDULER_WARNINGS.get(health, ("stale", None))
    return _result("scheduler", CheckStatus.WARN, state, fix_key=fix)


_AUTOREPLY_LEVELS: Final = {
    "off": (CheckStatus.INFO, None),
    "halted": (CheckStatus.FAIL, LOCK_FIX_KEY),
    "rules_invalid": (CheckStatus.FAIL, "doctor.fix.autoreply_rules"),
    "no_runner": (CheckStatus.WARN, "doctor.fix.scheduler_install"),
    "paused": (CheckStatus.WARN, "doctor.fix.autoreply_resume"),
    "rules_missing": (CheckStatus.WARN, "doctor.fix.autoreply_rules_init"),
    "first_check": (CheckStatus.INFO, None),
    "stale": (CheckStatus.WARN, None),
    "ai_on": (CheckStatus.INFO, None),
    "pass": (CheckStatus.PASS, None),
}


def check_autoreply(status: AutoreplyStatus | None, now: datetime) -> CheckResult:
    """How are the automatic comment replies? Local facts only (counts, times, rule ids): no Graph call."""
    if status is None:
        return _result("autoreply", CheckStatus.SKIP, "not_used")
    state = health(status, now.timestamp()).rsplit(".", 1)[1]
    level, fix = _AUTOREPLY_LEVELS[state]
    minutes = 0 if status.last_poll_at is None else max(0, int((now.timestamp() - status.last_poll_at) // 60))
    fields: dict[str, str | int] = {
        "answered": status.counts.answered,
        "waiting": status.counts.waiting,
        "minutes": minutes,
        "ids": ", ".join(status.rule_ids) or "-",
        "mode": status.ai,
    }
    result = _result("autoreply", level, state, fields=fields, fix_key=fix)
    if state == "halted":
        return result.model_copy(update={"note_keys": ("doctor.scheduler.resume_note",)})
    return result


# --- network checks ---

SKIP_NO_TOKEN: Final = "doctor.skip.no_token"  # noqa: S105 - message key, not a secret
SKIP_NO_APP: Final = "doctor.skip.no_app_credentials"
SKIP_NO_IG_ID: Final = "doctor.skip.no_ig_user_id"
SKIP_FIX_TOKEN: Final = "doctor.skip.fix_token_first"  # noqa: S105 - message key, not a secret
SKIP_NO_MORE_CALLS: Final = "doctor.skip.avoid_longer_block"
SKIP_UNREADABLE: Final = "doctor.skip.token_unreadable"


def _skip(check_id: str, key: str) -> CheckResult:
    return CheckResult(id=check_id, status=CheckStatus.SKIP, message_key=key)


def _stop_for(kind: ErrorKind) -> str | None:
    """The skip message for the remaining network checks after a failure of this kind."""
    if kind in (ErrorKind.ACCOUNT_LOCKED, ErrorKind.RATE_LIMITED):
        return SKIP_NO_MORE_CALLS
    if kind is ErrorKind.TOKEN_INVALID:
        return SKIP_FIX_TOKEN
    return None


def _failure(check_id: str, err: GraphError) -> CheckResult:
    fields: dict[str, str | int] = {}
    if err.retry_after_minutes:
        fields["minutes"] = err.retry_after_minutes
    return CheckResult(
        id=check_id,
        status=CheckStatus.FAIL,
        message_key=f"doctor.{check_id}.fail",
        fields=fields,
        fix_key=err.hint_key,
        support_details=err.support_details(),
    )


def _days_until(timestamp: int, now: datetime) -> int:
    return int((datetime.fromtimestamp(timestamp, tz=now.tzinfo) - now).total_seconds() // 86400)


def check_token(info: TokenInfo, configured_app_id: str | None, now: datetime) -> CheckResult:
    """Pure: judge a debug_token answer."""
    if not info.is_valid:
        err = info.error
        kind, hint = classify(None, err.code if err else None, err.subcode if err else None)
        if kind is ErrorKind.UNKNOWN:
            hint = "fix.token_invalid"
        return CheckResult(
            id="token",
            status=CheckStatus.FAIL,
            message_key="doctor.token.fail",
            fix_key=hint,
            support_details=support_code(err.code, err.subcode) if err else None,
        )
    fields: dict[str, str | int] = {}
    if info.app_id:
        fields["app_id"] = info.app_id
    if configured_app_id is not None and info.app_id != configured_app_id:
        return _result("token", CheckStatus.WARN, "app_mismatch", fields=fields)
    if info.expires_at:
        days = _days_until(info.expires_at, now)
        fields["days"] = days
        if days < TOKEN_EXPIRY_WARN_DAYS:
            return _result("token", CheckStatus.WARN, "warn_expiring", fields=fields)
    if info.data_access_expires_at:
        days = _days_until(info.data_access_expires_at, now)
        fields["data_access_days"] = days
        if days < TOKEN_EXPIRY_WARN_DAYS:
            return _result("token", CheckStatus.WARN, "warn_data_access", fields=fields)
    return _result("token", CheckStatus.PASS, "pass", fields=fields)


def check_permissions(scopes: list[str]) -> CheckResult:
    """Pure: the read permission is required; missing Facebook Login extras or read-tool permissions warn."""
    held = set(scopes)
    if not held.intersection(READ_PERMISSIONS):
        return _result(
            "permissions",
            CheckStatus.FAIL,
            "fail",
            fields={"permission": READ_PERMISSIONS[0]},
            fix_key="fix.permission_missing",
        )
    facebook_login = READ_PERMISSIONS[0] in held
    fields: dict[str, str | int] = {}
    if facebook_login:
        missing_pages = [p for p in FACEBOOK_LOGIN_PERMISSIONS if p not in held]
        if missing_pages:
            fields["missing"] = ",".join(missing_pages)
    missing_read = [
        f"{facebook_name if facebook_login else instagram_name}={area}"
        for facebook_name, instagram_name, area in READ_TOOL_PERMISSIONS
        if (facebook_name if facebook_login else instagram_name) not in held
    ]
    if missing_read:
        fields["missing_read"] = ",".join(missing_read)
    if "missing" in fields and missing_read:
        return _result("permissions", CheckStatus.WARN, "warn_both", fields=fields)
    if missing_read:
        return _result("permissions", CheckStatus.WARN, "warn_read_tools", fields=fields)
    if "missing" in fields:
        return _result("permissions", CheckStatus.WARN, "warn", fields=fields)
    return _result("permissions", CheckStatus.PASS, "pass", fields=fields)


def _write_features_off(settings: Settings, scopes: list[str] | None) -> CheckResult:
    """No write feature is on: still say which write permissions the token lacks, for later."""
    if scopes is None:
        return _result("write_permissions", CheckStatus.SKIP, "not_used")
    held = frozenset(scopes)
    missing = [
        name
        for capability in CAPABILITY_STEMS
        if (name := missing_for_capability(capability, settings.graph_host, held)) is not None
    ]
    if not missing:
        return _result("write_permissions", CheckStatus.SKIP, "not_used")
    return _result(
        "write_permissions", CheckStatus.INFO, "off_missing", fields={"missing_write": ", ".join(missing)}
    )


def check_write_permissions(settings: Settings, scopes: list[str] | None) -> CheckResult:
    """Pure: for each ENABLED write capability, is its Meta permission in the token? Names only."""
    if not settings.write_capabilities:
        return _write_features_off(settings, scopes)
    if scopes is None:
        return _result("write_permissions", CheckStatus.SKIP, "unknown")
    held = frozenset(scopes)
    missing = [
        name
        for capability in settings.write_capabilities
        if (name := missing_for_capability(capability, settings.graph_host, held)) is not None
    ]
    if not missing:
        return _result("write_permissions", CheckStatus.PASS, "pass")
    return _result(
        "write_permissions",
        CheckStatus.WARN,
        "warn",
        fields={"missing_write": ", ".join(missing)},
        fix_key="doctor.fix.write_permissions",
    )


def check_quota(limit: PublishingLimit) -> CheckResult:
    """Pure: publishing quota used in the rolling window."""
    if limit.quota_usage is None or not limit.quota_total:
        return _result("quota", CheckStatus.INFO, "unknown")
    fields: dict[str, str | int] = {"used": limit.quota_usage, "total": limit.quota_total}
    if limit.quota_usage / limit.quota_total >= QUOTA_WARN_RATIO:
        return _result("quota", CheckStatus.WARN, "warn", fields=fields)
    return _result("quota", CheckStatus.PASS, "pass", fields=fields)


def _account_ok(username: str | None, media_count: int | None) -> CheckResult:
    fields: dict[str, str | int] = {}
    if username is not None:
        fields["username"] = username
    if media_count is not None:
        fields["media_count"] = media_count
    return _result("account", CheckStatus.PASS, "pass", fields=fields)


async def _token_stage(
    app_id: str, app_secret: SecretStr, client: GraphClient, configured_app_id: str, now: datetime
) -> tuple[CheckResult, CheckResult, str | None, list[str] | None]:
    """Token and permissions checks (one call). Returns the stop-skip key, if any."""
    try:
        info = await client.inspect_token(app_id, app_secret)
    except GraphError as err:
        stop = _stop_for(err.kind) or SKIP_UNREADABLE
        return _failure("token", err), _skip("permissions", stop), stop, None
    token = check_token(info, configured_app_id, now)
    if token.status is CheckStatus.FAIL:
        code = info.error.code if info.error else None
        subcode = info.error.subcode if info.error else None
        stop = _stop_for(classify(None, code, subcode)[0]) or SKIP_FIX_TOKEN
        return token, _skip("permissions", stop), stop, None
    return token, check_permissions(info.scopes), None, list(info.scopes)


async def _account_stage(ig_user_id: str, client: GraphClient) -> tuple[CheckResult, CheckResult]:
    """Account and quota checks (two calls); the quota call is skipped after a block."""
    try:
        account = await read_account(client, ig_user_id)
    except GraphError as err:
        stop = _stop_for(err.kind)
        if stop is not None:
            return _failure("account", err), _skip("quota", stop)
        return _failure("account", err), await _quota_only(ig_user_id, client)
    return _account_ok(account.username, account.media_count), await _quota_only(ig_user_id, client)


async def _quota_only(ig_user_id: str, client: GraphClient) -> CheckResult:
    try:
        limit = await read_publishing_limit(client, ig_user_id)
    except GraphError as err:
        return _failure("quota", err)
    return check_quota(limit)


async def run_doctor(inputs: DoctorInputs, client: GraphClient | None) -> DoctorReport:
    """Local checks first, then at most three paced calls (token, account, quota)."""
    settings = inputs.loaded.settings
    results: dict[str, CheckResult] = {
        "config_sources": check_config_sources(inputs.loaded),
        "env_permissions": check_env_permissions(
            inputs.env_file_mode,
            is_windows=inputs.is_windows,
            file_name=inputs.loaded.env_file.name if inputs.loaded.env_file else ".env",
        ),
        "access_token": check_access_token(inputs.token, inputs.token_presence, inputs.keyring_status),
        "app_credentials": check_app_credentials(settings.app_id, inputs.app_secret),
        "ig_account_id": check_ig_account_id(settings.ig_user_id),
    }
    stop: str | None = None
    scopes: list[str] | None = None
    if client is None or inputs.token is None:
        for name in ("token", "permissions", "account", "quota"):
            results[name] = _skip(name, SKIP_NO_TOKEN)
    else:
        if inputs.app_secret is None or settings.app_id is None:
            results["token"] = _skip("token", SKIP_NO_APP)
            results["permissions"] = _skip("permissions", SKIP_NO_APP)
        else:
            results["token"], results["permissions"], stop, scopes = await _token_stage(
                settings.app_id, inputs.app_secret.value, client, settings.app_id, inputs.now
            )
        if stop is not None:
            results["account"] = _skip("account", stop)
            results["quota"] = _skip("quota", stop)
        elif settings.ig_user_id is None:
            results["account"] = _skip("account", SKIP_NO_IG_ID)
            results["quota"] = _skip("quota", SKIP_NO_IG_ID)
        else:
            results["account"], results["quota"] = await _account_stage(settings.ig_user_id, client)
    observed = client.last_api_version if client is not None else None
    results["api_version"] = check_api_version(settings.graph_version, observed)
    results["usage"] = check_usage(client.last_usage if client is not None else None)
    results["write_permissions"] = check_write_permissions(settings, scopes)
    results["write_state"] = check_write_state(settings)
    results["meta_halt"] = check_meta_halt(inputs.meta_halt, inputs.now)
    results["approval_mode"] = check_approval_mode(settings.approval_mode)
    results["media_bucket"] = check_media_bucket(
        inputs.bucket_status, extra_installed=inputs.s3_extra_installed, base_is_r2_dev=inputs.base_is_r2_dev
    )
    results["timezone"] = check_timezone(settings, inputs.local_zone)
    results["scheduler"] = check_scheduler(settings, inputs.runner_status, inputs.now)
    results["autoreply"] = check_autoreply(inputs.autoreply_status, inputs.now)
    return DoctorReport(checks=[results[name] for name in CHECK_ORDER], granted_scopes=scopes)

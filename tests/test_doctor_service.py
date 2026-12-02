"""run_doctor against the fake Graph: ordering, error mapping, stop rules, call counts, no secrets."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.credentials.provider import SecretPresence, TokenLookup
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.i18n.catalog import MESSAGES
from feedhelm_mcp.services.doctor import (
    FACEBOOK_LOGIN_PERMISSIONS,
    READ_TOOL_PERMISSIONS,
    CheckStatus,
    DoctorInputs,
    DoctorReport,
    run_doctor,
)
from tests.fakes.graph_fixtures import (
    debug_token_payload,
    error_body,
    ig_account_payload,
    publishing_limit_payload,
    usage_headers,
)

APP_ID = "1234567890"
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
FB_READ_TOOLS = tuple(p[0] for p in READ_TOOL_PERMISSIONS)
IG_READ_TOOLS = tuple(p[1] for p in READ_TOOL_PERMISSIONS)
ALL_SCOPES = ("instagram_basic", *FACEBOOK_LOGIN_PERMISSIONS, *FB_READ_TOOLS)
ORDER = [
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
]


def _inputs(
    tmp_path: Path,
    token_value: str | None,
    secret_value: str | None,
    *,
    app_id: str | None = APP_ID,
    ig_id: str | None = IG_ID,
    graph_version: str | None = None,
) -> DoctorInputs:
    lines = []
    if app_id:
        lines.append(f"FEEDHELM_APP_ID={app_id}")
    if ig_id:
        lines.append(f"FEEDHELM_IG_USER_ID={ig_id}")
    env_file = tmp_path / "d.env"
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    overrides = {"graph_version": graph_version} if graph_version else {}
    return DoctorInputs(
        loaded=load_settings(env_file=env_file, overrides=overrides),
        token=None if token_value is None else TokenLookup(value=SecretStr(token_value), source="env"),
        app_secret=None if secret_value is None else TokenLookup(value=SecretStr(secret_value), source="env"),
        token_presence=SecretPresence(env=token_value is not None, keyring=False, dotenv=False),
        keyring_status="available",
        env_file_mode=0o100600,
        is_windows=False,
        now=NOW,
    )


def _routes(
    fake_graph: respx.MockRouter,
    *,
    debug: dict[str, object] | None = None,
    debug_status: int = 200,
    account_status: int = 200,
    account_body: dict[str, object] | None = None,
    quota_usage: int = 2,
    headers: dict[str, str] | None = None,
) -> tuple[respx.Route, respx.Route, respx.Route]:
    debug_route = fake_graph.get("/v27.0/debug_token").respond(
        debug_status,
        json=debug if debug is not None else debug_token_payload(scopes=ALL_SCOPES),
        headers=headers or {},
    )
    account_route = fake_graph.get(f"/v27.0/{IG_ID}").respond(
        account_status,
        json=account_body if account_body is not None else ig_account_payload(),
        headers=headers or {},
    )
    quota_route = fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(
        200, json=publishing_limit_payload(quota_usage), headers=headers or {}
    )
    return debug_route, account_route, quota_route


def _status(report: DoctorReport, check_id: str) -> CheckStatus:
    return next(c.status for c in report.checks if c.id == check_id)


def _get(report: DoctorReport, check_id: str):
    return next(c for c in report.checks if c.id == check_id)


async def _run(
    graph_client: GraphClient, tmp_path: Path, canary: str, meta_like_canary: str, **kw: object
) -> DoctorReport:
    inputs = _inputs(tmp_path, meta_like_canary, canary, **kw)  # type: ignore[arg-type]
    return await run_doctor(inputs, graph_client)


async def test_all_good(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert [c.id for c in report.checks] == ORDER
    assert _status(report, "token") is CheckStatus.PASS
    assert _status(report, "permissions") is CheckStatus.PASS
    account = _get(report, "account")
    assert account.status is CheckStatus.PASS
    assert account.fields["username"] == "example_account" and account.fields["media_count"] == 3
    quota = _get(report, "quota")
    assert quota.status is CheckStatus.PASS
    assert quota.fields["used"] == 2 and quota.fields["total"] == 50
    assert report.exit_code == 0
    assert len(fake_graph.calls) == 3


async def test_every_message_key_in_catalog(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    for check in report.checks:
        assert check.message_key in MESSAGES


async def test_token_expiring_soon_warns(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    expires = int((NOW + timedelta(days=10)).timestamp())
    _routes(fake_graph, debug=debug_token_payload(scopes=ALL_SCOPES, expires_at=expires))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    token = _get(report, "token")
    assert token.status is CheckStatus.WARN and token.fields["days"] == 10
    assert report.exit_code == 0


async def test_data_access_expiring_soon_warns(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    soon = int((NOW + timedelta(days=5)).timestamp())
    _routes(fake_graph, debug=debug_token_payload(scopes=ALL_SCOPES, data_access_expires_at=soon))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    token = _get(report, "token")
    assert token.status is CheckStatus.WARN
    assert token.message_key == "doctor.token.warn_data_access"


async def test_invalid_token_stops_after_one_call(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    err = {"code": 190, "message": "expired", "subcode": 463}
    _debug, account, quota = _routes(
        fake_graph, debug=debug_token_payload(is_valid=False, scopes=ALL_SCOPES, error=err)
    )
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    token = _get(report, "token")
    assert token.status is CheckStatus.FAIL and token.fix_key == "fix.token_invalid"
    assert token.support_details == "code 190/463"
    for name in ("account", "quota"):
        assert _get(report, name).status is CheckStatus.SKIP
        assert _get(report, name).message_key == "doctor.skip.fix_token_first"
    assert len(fake_graph.calls) == 1 and account.call_count == 0 and quota.call_count == 0
    assert report.exit_code == 1


async def test_invalid_token_http_error_also_stops(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    _routes(fake_graph, debug=error_body(190, 463, message="expired"), debug_status=400)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert _get(report, "token").fix_key == "fix.token_invalid"
    assert _status(report, "account") is CheckStatus.SKIP
    assert len(fake_graph.calls) == 1


async def test_account_lock_skips_the_rest(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, debug=error_body(200, 5258005, message="locked"), debug_status=400)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    token = _get(report, "token")
    assert token.status is CheckStatus.FAIL and token.fix_key == "fix.account_locked"
    for name in ("permissions", "account", "quota"):
        assert _get(report, name).message_key == "doctor.skip.avoid_longer_block"
    assert len(fake_graph.calls) == 1
    assert report.exit_code == 1


async def test_rate_limit_on_account_skips_quota(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    buc = {IG_ID: [{"call_count": 100, "estimated_time_to_regain_access": 12, "type": "instagram"}]}
    _debug, account, quota = _routes(
        fake_graph,
        account_body=error_body(4, message="slow down"),
        account_status=400,
    )
    account.respond(400, json=error_body(4, message="slow down"), headers=usage_headers(buc=buc))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    acct = _get(report, "account")
    assert acct.status is CheckStatus.FAIL and acct.fix_key == "fix.rate_limited"
    assert acct.fields["minutes"] == 12
    assert _get(report, "quota").message_key == "doctor.skip.avoid_longer_block"
    assert quota.call_count == 0


async def test_app_mismatch_warns(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, debug=debug_token_payload(scopes=ALL_SCOPES, app_id="999"))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    token = _get(report, "token")
    assert token.status is CheckStatus.WARN and token.message_key == "doctor.token.app_mismatch"


async def test_missing_read_permission_fails(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, debug=debug_token_payload(scopes=("pages_show_list",)))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    perms = _get(report, "permissions")
    assert perms.status is CheckStatus.FAIL
    assert perms.fix_key == "fix.permission_missing" and perms.fields["permission"] == "instagram_basic"
    assert report.exit_code == 1


async def test_instagram_login_permission_is_enough(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    _routes(fake_graph, debug=debug_token_payload(scopes=("instagram_business_basic", *IG_READ_TOOLS)))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert _status(report, "permissions") is CheckStatus.PASS


async def test_missing_pages_permissions_warn(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, debug=debug_token_payload(scopes=("instagram_basic", *FB_READ_TOOLS)))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    perms = _get(report, "permissions")
    assert perms.status is CheckStatus.WARN
    assert "pages_show_list" in str(perms.fields["missing"])


async def test_missing_read_tool_permissions_warn(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    _routes(fake_graph, debug=debug_token_payload(scopes=("instagram_basic", *FACEBOOK_LOGIN_PERMISSIONS)))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    perms = _get(report, "permissions")
    assert perms.status is CheckStatus.WARN
    assert perms.message_key == "doctor.permissions.warn_read_tools"
    assert "instagram_content_publish" in str(perms.fields["missing_read"])
    assert "instagram_business" not in str(perms.fields["missing_read"])
    assert report.exit_code == 0


async def test_quota_near_limit_warns(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, quota_usage=45)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert _status(report, "quota") is CheckStatus.WARN


async def test_no_token_makes_no_calls(fake_graph, tmp_path, canary):
    inputs = _inputs(tmp_path, None, canary)
    report = await run_doctor(inputs, None)
    assert _status(report, "access_token") is CheckStatus.FAIL
    for name in ("token", "permissions", "account", "quota"):
        assert _get(report, name).status is CheckStatus.SKIP
        assert _get(report, name).message_key == "doctor.skip.no_token"
    assert len(fake_graph.calls) == 0 and report.exit_code == 1


@pytest.mark.parametrize("missing", ["app_id", "secret"])
async def test_missing_app_credentials_still_reads_account(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary, missing
):
    _debug, account, quota = _routes(fake_graph)
    inputs = _inputs(
        tmp_path,
        meta_like_canary,
        None if missing == "secret" else canary,
        app_id=None if missing == "app_id" else APP_ID,
    )
    report = await run_doctor(inputs, graph_client)
    for name in ("token", "permissions"):
        assert _get(report, name).message_key == "doctor.skip.no_app_credentials"
    assert _status(report, "account") is CheckStatus.PASS and _status(report, "quota") is CheckStatus.PASS
    assert _debug.call_count == 0 and account.call_count == 1 and quota.call_count == 1
    assert _status(report, "app_credentials") is CheckStatus.FAIL


async def test_missing_ig_id_skips_account_and_quota(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    _routes(fake_graph)
    inputs = _inputs(tmp_path, meta_like_canary, canary, ig_id=None)
    report = await run_doctor(inputs, graph_client)
    assert _get(report, "account").message_key == "doctor.skip.no_ig_user_id"
    assert _status(report, "ig_account_id") is CheckStatus.FAIL
    assert len(fake_graph.calls) == 1


async def test_api_version_uses_observed_header(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, headers={"facebook-api-version": "v27.0"})
    report = await _run(graph_client, tmp_path, canary, meta_like_canary, graph_version="v26.0")
    version = _get(report, "api_version")
    assert version.status is CheckStatus.WARN and version.message_key == "doctor.api_version.upgraded"


async def test_usage_uses_last_observed(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, headers=usage_headers(app={"call_count": 90}))
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert _status(report, "usage") is CheckStatus.WARN


async def test_never_raises_and_no_secret_in_any_scenario(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    echo = error_body(190, 463, message=f"bad token {meta_like_canary} and {canary}")
    _routes(fake_graph, debug=echo, debug_status=400)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    dumped = report.model_dump_json() + repr(report)
    assert canary not in dumped and meta_like_canary not in dumped


async def test_no_secret_in_good_run(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    dumped = report.model_dump_json()
    assert canary not in dumped and meta_like_canary not in dumped
    assert DoctorReport.model_config.get("extra") == "forbid"


async def test_report_is_flagged_locked_for_the_lock_fixture(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    _routes(fake_graph, debug=error_body(200, 5258005, message="locked"), debug_status=400)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert report.locked is True


async def test_report_is_not_locked_when_all_good_or_only_rate_limited(
    graph_client, fake_graph, tmp_path, canary, meta_like_canary
):
    _routes(fake_graph)
    assert (await _run(graph_client, tmp_path, canary, meta_like_canary)).locked is False


async def test_rate_limit_is_not_a_lock(graph_client, fake_graph, tmp_path, canary, meta_like_canary):
    _routes(fake_graph, account_body=error_body(4, message="slow down"), account_status=400)
    report = await _run(graph_client, tmp_path, canary, meta_like_canary)
    assert report.locked is False


async def test_media_bucket_check_follows_the_inputs(tmp_path, canary):
    import dataclasses

    from feedhelm_mcp.publish.bucket import BucketStatus
    from feedhelm_mcp.services.doctor import CheckStatus, run_doctor

    base = _inputs(tmp_path, None, None)
    default = await run_doctor(base, None)
    assert next(c for c in default.checks if c.id == "media_bucket").status is CheckStatus.SKIP
    partial = dataclasses.replace(
        base, bucket_status=BucketStatus(status="partial", missing=("s3_bucket",)), s3_extra_installed=True
    )
    report = await run_doctor(partial, None)
    check = next(c for c in report.checks if c.id == "media_bucket")
    assert check.status is CheckStatus.FAIL and check.fields == {"missing_bucket": "s3_bucket"}
    assert report.exit_code == 1
    ready = dataclasses.replace(
        base,
        bucket_status=BucketStatus(status="configured", missing=()),
        s3_extra_installed=True,
        base_is_r2_dev=True,
    )
    check = next(c for c in (await run_doctor(ready, None)).checks if c.id == "media_bucket")
    assert check.message_key == "doctor.media_bucket.r2_dev"


async def test_scheduler_check_precedes_autoreply_and_follows_the_inputs(tmp_path, canary):
    import dataclasses

    from feedhelm_mcp.config.settings import load_settings
    from feedhelm_mcp.scheduling.status import RunnerStatus
    from feedhelm_mcp.services.doctor import CheckStatus, run_doctor

    base = _inputs(tmp_path, None, None)
    default = await run_doctor(base, None)
    assert [c.id for c in default.checks][-3:] == ["timezone", "scheduler", "autoreply"]
    assert default.checks[-2].message_key == "doctor.scheduler.not_used"
    status = RunnerStatus(True, True, True, True, NOW.timestamp() - 60, None, None)
    publish = load_settings(overrides={"write_capabilities": ["publish"]})
    ready = dataclasses.replace(base, loaded=publish, runner_status=status)
    check = next(c for c in (await run_doctor(ready, None)).checks if c.id == "scheduler")
    assert check.status is CheckStatus.PASS and check.fields == {"minutes": 1}
    halted = dataclasses.replace(
        ready, runner_status=dataclasses.replace(status, halted_reason="account_locked")
    )
    report = await run_doctor(halted, None)
    scheduler = next(c for c in report.checks if c.id == "scheduler")
    assert scheduler.status is CheckStatus.FAIL and report.locked is True and report.exit_code == 1

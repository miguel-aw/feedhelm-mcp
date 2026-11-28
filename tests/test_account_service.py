"""Account service: token-free VerifyReport from debug_token and the IG account read."""

import itertools
from datetime import UTC, datetime, timedelta

import pytest
import respx
from pydantic import SecretStr

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.client import GraphClient
from feedhelm_mcp.graph.errors import ErrorKind
from feedhelm_mcp.graph.models import IgAccount, TokenInfo
from feedhelm_mcp.services.account import (
    VerifyReport,
    build_verify_report,
    read_account,
    read_publishing_limit,
    run_verify,
)
from tests.fakes.graph_fixtures import (
    debug_token_payload,
    error_body,
    ig_account_payload,
    publishing_limit_payload,
)

APP_ID = "1234567890"
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _info(**kw) -> TokenInfo:
    return TokenInfo.model_validate(debug_token_payload(**kw)["data"])


def _acct() -> IgAccount:
    return IgAccount.model_validate(ig_account_payload())


def _build(info: TokenInfo, account=None, app_id: str | None = APP_ID, source="env") -> VerifyReport:
    return build_verify_report(info, account, configured_app_id=app_id, token_source=source, now=NOW)


def _settings(**kw) -> Settings:
    base = {"app_id": APP_ID, "ig_user_id": IG_ID}
    base.update(kw)
    return Settings(**base)


# --- pure report ---


def test_never_expires_when_zero():
    report = _build(_info(expires_at=0), _acct())
    assert report.never_expires is True
    assert report.expires_at is None and report.days_left is None


def test_expiry_and_days_left():
    ts = int((NOW + timedelta(days=42)).timestamp())
    report = _build(_info(expires_at=ts), _acct())
    assert report.never_expires is False
    assert report.expires_at == NOW + timedelta(days=42)
    assert report.days_left == 42


def test_data_access_expiry_reported():
    ts = int((NOW + timedelta(days=90)).timestamp())
    report = _build(_info(data_access_expires_at=ts), _acct())
    assert report.data_access_expires_at == NOW + timedelta(days=90)


def test_app_id_match_and_mismatch():
    assert _build(_info(), _acct()).app_id_matches is True
    mismatch = _build(_info(app_id="999"), _acct())
    assert mismatch.app_id_matches is False and mismatch.ok is False


def test_invalid_token_maps_to_fix():
    err = {"code": 190, "message": "expired", "subcode": 463}
    report = _build(_info(is_valid=False, error=err))
    assert report.token_valid is False and report.ok is False
    assert report.problem_kind is ErrorKind.TOKEN_INVALID
    assert report.hint_key == "fix.token_invalid"
    assert report.support_details == "code 190/463"


def test_ok_report_fields():
    report = _build(_info(scopes=("instagram_basic", "pages_show_list")), _acct(), source="keyring")
    assert report.ok is True
    assert report.username == "example_account" and report.media_count == 3
    assert report.scopes == ["instagram_basic", "pages_show_list"]
    assert report.token_source == "keyring" and report.app_id == APP_ID


# --- run_verify against the fake Graph ---


def _routes(fake_graph: respx.MockRouter, *, valid=True, error=None):
    debug = fake_graph.get("/v27.0/debug_token").respond(
        200, json=debug_token_payload(is_valid=valid, error=error)
    )
    account = fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    me = fake_graph.get("/v27.0/me").respond(200, json={})
    return debug, account, me


async def test_run_verify_ok(graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str):
    _debug, account, me = _routes(fake_graph)
    report = await run_verify(
        graph_client, _settings(), app_secret=SecretStr(canary), token_source="env", now=NOW
    )
    assert report.ok is True and report.username == "example_account" and report.media_count == 3
    assert report.token_source == "env"
    assert account.calls.last.request.url.params["fields"] == "username,media_count"
    assert me.call_count == 0
    assert canary not in report.model_dump_json()


async def test_invalid_token_skips_account(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str
):
    _, account, _ = _routes(fake_graph, valid=False, error={"code": 190, "message": "x", "subcode": 463})
    report = await run_verify(
        graph_client, _settings(), app_secret=SecretStr(canary), token_source="env", now=NOW
    )
    assert report.ok is False and report.problem_kind is ErrorKind.TOKEN_INVALID
    assert account.call_count == 0


NAMES = ["access_token", "app_secret", "app_id", "ig_user_id"]
COMBOS = [c for n in range(1, 5) for c in itertools.combinations(NAMES, n)]


@pytest.mark.parametrize("missing", COMBOS)
async def test_missing_config_makes_no_calls(
    fake_graph: respx.MockRouter, canary: str, meta_like_canary: str, graph_settings, missing, fake_clock
):
    from feedhelm_mcp.graph.client import graph_session
    from feedhelm_mcp.redact.redactor import Redactor

    settings = _settings(
        app_id=None if "app_id" in missing else APP_ID,
        ig_user_id=None if "ig_user_id" in missing else IG_ID,
    )
    token = None if "access_token" in missing else SecretStr(meta_like_canary)
    secret = None if "app_secret" in missing else SecretStr(canary)
    async with graph_session(
        settings, token, Redactor(), clock=fake_clock.now, sleep=fake_clock.sleep
    ) as client:
        # Contract: the shell passes no client when there is no token.
        used = None if token is None else client
        report = await run_verify(used, settings, app_secret=secret, token_source="env", now=NOW)
    assert sorted(report.missing) == sorted(missing)
    assert report.ok is False
    assert len(fake_graph.calls) == 0
    assert canary not in report.model_dump_json() and meta_like_canary not in report.model_dump_json()


async def test_client_none_means_missing_token(fake_graph: respx.MockRouter, canary: str):
    report = await run_verify(None, _settings(), app_secret=SecretStr(canary), token_source=None, now=NOW)
    assert report.missing == ["access_token"] and len(fake_graph.calls) == 0


async def test_graph_error_maps_without_raising(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str
):
    fake_graph.get("/v27.0/debug_token").respond(400, json=error_body(200, 5258005, message="locked"))
    account = fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    report = await run_verify(
        graph_client, _settings(), app_secret=SecretStr(canary), token_source="env", now=NOW
    )
    assert report.ok is False
    assert report.problem_kind is ErrorKind.ACCOUNT_LOCKED
    assert report.hint_key == "fix.account_locked"
    assert account.call_count == 0


async def test_account_read_error_maps(graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str):
    fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload())
    fake_graph.get(f"/v27.0/{IG_ID}").respond(400, json=error_body(10, message="no permission"))
    report = await run_verify(
        graph_client, _settings(), app_secret=SecretStr(canary), token_source="env", now=NOW
    )
    assert report.ok is False and report.problem_kind is ErrorKind.PERMISSION
    assert report.token_valid is True


async def test_report_never_holds_credentials(
    graph_client: GraphClient, fake_graph: respx.MockRouter, canary: str, meta_like_canary: str
):
    _routes(fake_graph)
    report = await run_verify(
        graph_client, _settings(), app_secret=SecretStr(canary), token_source="env", now=NOW
    )
    dumped = report.model_dump_json() + repr(report)
    assert canary not in dumped and meta_like_canary not in dumped
    assert VerifyReport.model_config.get("extra") == "forbid"


async def test_read_account_uses_ig_id_and_fields(graph_client: GraphClient, fake_graph: respx.MockRouter):
    route = fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    acct = await read_account(graph_client, IG_ID)
    assert acct.username == "example_account"
    assert route.calls.last.request.url.params["fields"] == "username,media_count"


async def test_read_publishing_limit(graph_client: GraphClient, fake_graph: respx.MockRouter):
    route = fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(
        200, json=publishing_limit_payload(2)
    )
    lim = await read_publishing_limit(graph_client, IG_ID)
    assert (lim.quota_usage, lim.quota_total, lim.quota_duration) == (2, 50, 86400)
    assert route.calls.last.request.url.params["fields"] == "config,quota_usage"


def test_wait_minutes_mirrors_the_wait_meta_asked_for() -> None:
    assert VerifyReport().wait_minutes is None
    assert VerifyReport(retry_after_minutes=20).wait_minutes == 20

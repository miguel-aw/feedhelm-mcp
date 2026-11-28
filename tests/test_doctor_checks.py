"""Doctor local checks: pure functions returning token-free CheckResult values."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from feedhelm_mcp.config.settings import load_settings
from feedhelm_mcp.credentials.provider import SecretPresence, TokenLookup
from feedhelm_mcp.graph.usage import UsageSnapshot
from feedhelm_mcp.i18n.catalog import MESSAGES, t
from feedhelm_mcp.publish.bucket import BucketStatus
from feedhelm_mcp.services.doctor import (
    READ_TOOL_PERMISSIONS,
    CheckResult,
    CheckStatus,
    DoctorReport,
    check_access_token,
    check_api_version,
    check_app_credentials,
    check_approval_mode,
    check_config_sources,
    check_env_permissions,
    check_ig_account_id,
    check_media_bucket,
    check_permissions,
    check_scheduler,
    check_usage,
    check_write_state,
)

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _lookup(value: str, source: str = "env") -> TokenLookup:
    return TokenLookup(value=SecretStr(value), source=source)  # type: ignore[arg-type]


def _presence(env=False, keyring: bool | None = False, dotenv=False) -> SecretPresence:
    return SecretPresence(env=env, keyring=keyring, dotenv=dotenv)


# --- config sources ---


def test_config_sources_lists_every_field_with_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    env_file = tmp_path / "x.env"
    env_file.write_text("FEEDHELM_APP_ID=111\n", encoding="utf-8")
    monkeypatch.setenv("FEEDHELM_APPROVAL_MODE", "confirm")
    loaded = load_settings(env_file=env_file, overrides={"graph_version": "v26.0"})
    result = check_config_sources(loaded)
    assert result.status is CheckStatus.PASS and result.id == "config_sources"
    assert result.fields["graph_version"] == "cli"
    assert result.fields["approval_mode"] == "env"
    assert result.fields["app_id"] == "dotenv"
    assert result.fields["log_level"] == "default"
    assert set(loaded.field_sources) <= set(result.fields)


def test_config_sources_shows_file_names_only(tmp_path: Path):
    env_file = tmp_path / "x.env"
    env_file.write_text("FEEDHELM_APP_ID=111\n", encoding="utf-8")
    result = check_config_sources(load_settings(env_file=env_file))
    assert result.fields["env_file"] == "x.env"
    assert result.fields["env_file_found"] == 1
    assert result.fields["config_file_found"] == 0
    dumped = result.model_dump_json()
    assert str(tmp_path) not in dumped
    assert "111" not in [v for v in result.fields.values()]


def test_config_sources_never_carries_values(tmp_path: Path):
    env_file = tmp_path / "x.env"
    env_file.write_text("FEEDHELM_APP_ID=987654321\n", encoding="utf-8")
    result = check_config_sources(load_settings(env_file=env_file))
    assert "987654321" not in result.model_dump_json()


# --- .env permissions ---


def test_env_permissions_world_readable_warns():
    result = check_env_permissions(0o100644, is_windows=False)
    assert result.status is CheckStatus.WARN
    assert result.fix_key == "doctor.fix.env_permissions"


def test_env_permissions_private_passes():
    assert check_env_permissions(0o100600, is_windows=False).status is CheckStatus.PASS


@pytest.mark.parametrize("mode", [0o100640, 0o100604, 0o100660])
def test_env_permissions_any_group_or_other_bit_warns(mode: int):
    assert check_env_permissions(mode, is_windows=False).status is CheckStatus.WARN


def test_env_permissions_no_file_skips():
    assert check_env_permissions(None, is_windows=False).status is CheckStatus.SKIP


def test_env_permissions_windows_skips():
    assert check_env_permissions(0o100644, is_windows=True).status is CheckStatus.SKIP


# --- access token ---


def test_access_token_missing_fails_with_fix():
    result = check_access_token(None, _presence(), "available")
    assert result.status is CheckStatus.FAIL and result.fix_key == "fix.token_missing"
    assert result.fields["keyring_status"] == "available"


def test_access_token_ok_reports_source_only(canary: str):
    result = check_access_token(_lookup(canary, "keyring"), _presence(keyring=True), "available")
    assert result.status is CheckStatus.PASS
    assert result.fields["source"] == "keyring"
    assert canary not in result.model_dump_json()


def test_access_token_env_shadows_keychain(canary: str):
    result = check_access_token(_lookup(canary, "env"), _presence(env=True, keyring=True), "available")
    assert result.status is CheckStatus.WARN
    assert result.message_key == "doctor.access_token.shadowed"
    assert result.fields["source"] == "env"
    assert result.fields["shadowed"] == "keyring"


def test_access_token_reports_no_backend(canary: str):
    result = check_access_token(_lookup(canary, "dotenv"), _presence(dotenv=True, keyring=None), "no_backend")
    assert result.status is CheckStatus.PASS
    assert result.fields["keyring_status"] == "no_backend"


# --- app credentials and account id ---


def test_app_credentials_missing_either_fails():
    assert check_app_credentials(None, _lookup("s")).status is CheckStatus.FAIL
    assert check_app_credentials("123", None).status is CheckStatus.FAIL
    result = check_app_credentials(None, None)
    assert result.fix_key == "doctor.fix.app_credentials"


def test_app_credentials_ok_shows_id_not_secret(canary: str):
    result = check_app_credentials("123456", _lookup(canary))
    assert result.status is CheckStatus.PASS and result.fields["app_id"] == "123456"
    assert canary not in result.model_dump_json()


def test_ig_account_id():
    assert check_ig_account_id(None).status is CheckStatus.FAIL
    assert check_ig_account_id(None).fix_key == "doctor.fix.ig_user_id"
    ok = check_ig_account_id("1784000000")
    assert ok.status is CheckStatus.PASS and ok.fields["ig_user_id"] == "1784000000"


# --- api version ---


def test_api_version_latest_passes():
    assert check_api_version("v27.0", None).status is CheckStatus.PASS


def test_api_version_old_warns():
    result = check_api_version("v25.0", None)
    assert result.status is CheckStatus.WARN and result.message_key == "doctor.api_version.old"


def test_api_version_newer_passes_with_note():
    result = check_api_version("v28.0", None)
    assert result.status is CheckStatus.PASS and result.message_key == "doctor.api_version.newer"


def test_api_version_upgraded_by_meta_warns():
    result = check_api_version("v26.0", "v27.0")
    assert result.status is CheckStatus.WARN and result.message_key == "doctor.api_version.upgraded"
    assert result.fields["observed"] == "v27.0"


def test_api_version_same_observed_passes():
    assert check_api_version("v27.0", "v27.0").status is CheckStatus.PASS


# --- usage ---


def _usage(pct: int) -> UsageSnapshot:
    return UsageSnapshot(pct, None, None, None, None)


def test_usage_levels():
    assert check_usage(_usage(80)).status is CheckStatus.WARN
    assert check_usage(_usage(10)).status is CheckStatus.PASS
    assert check_usage(None).status is CheckStatus.SKIP
    assert check_usage(_usage(80)).fields["percent"] == 80


# --- static state ---


def test_write_state_is_off_info():
    result = check_write_state()
    assert result.status is CheckStatus.INFO and result.message_key == "doctor.write_state.off"


def test_approval_mode_info():
    assert check_approval_mode("auto").status is CheckStatus.INFO
    assert check_approval_mode("auto").message_key == "doctor.approval_mode.auto"
    assert check_approval_mode("confirm").message_key == "doctor.approval_mode.confirm"


def test_media_bucket_not_configured_skips():
    result = check_media_bucket()
    assert result.status is CheckStatus.SKIP and result.message_key == "doctor.media_bucket.not_configured"
    status = BucketStatus(status="not_configured", missing=())
    again = check_media_bucket(status, extra_installed=True)
    assert again.status is CheckStatus.SKIP and again.message_key == "doctor.media_bucket.not_configured"


def test_media_bucket_partial_fails_with_names_only():
    status = BucketStatus(status="partial", missing=("s3_bucket", "s3_endpoint"))
    result = check_media_bucket(status, extra_installed=True)
    assert result.status is CheckStatus.FAIL and result.message_key == "doctor.media_bucket.partial"
    assert result.fields == {"missing_bucket": "s3_bucket,s3_endpoint"}
    assert result.fix_key == "doctor.fix.media_bucket_partial"


def test_media_bucket_invalid_base_url_fails():
    result = check_media_bucket(BucketStatus(status="invalid_base_url", missing=()), extra_installed=True)
    assert result.status is CheckStatus.FAIL and result.message_key == "doctor.media_bucket.invalid_base_url"
    assert result.fix_key == "doctor.fix.media_bucket_invalid_base_url"


def test_media_bucket_configured_pass_warns_and_tip():
    ok = check_media_bucket(BucketStatus(status="configured", missing=()), extra_installed=True)
    assert ok.status is CheckStatus.PASS and ok.message_key == "doctor.media_bucket.pass"
    assert "1 day" in MESSAGES["doctor.media_bucket.pass"]["en"]
    r2 = check_media_bucket(
        BucketStatus(status="configured", missing=()), extra_installed=True, base_is_r2_dev=True
    )
    assert r2.status is CheckStatus.WARN and r2.message_key == "doctor.media_bucket.r2_dev"
    extra = check_media_bucket(BucketStatus(status="configured", missing=()), extra_installed=False)
    assert extra.status is CheckStatus.WARN and extra.message_key == "doctor.media_bucket.s3_extra_missing"
    assert extra.fix_key == "doctor.fix.s3_extra"
    both = check_media_bucket(
        BucketStatus(status="configured", missing=()), extra_installed=False, base_is_r2_dev=True
    )
    assert both.message_key == "doctor.media_bucket.s3_extra_missing"


def test_media_bucket_messages_exist_and_leak_nothing(canary: str):
    for status, kwargs in (
        (BucketStatus(status="partial", missing=("s3_bucket",)), {}),
        (BucketStatus(status="invalid_base_url", missing=()), {}),
        (BucketStatus(status="configured", missing=()), {"extra_installed": False}),
        (BucketStatus(status="configured", missing=()), {"base_is_r2_dev": True}),
        (BucketStatus(status="configured", missing=()), {}),
    ):
        result = check_media_bucket(status, **{"extra_installed": True, **kwargs})
        assert result.message_key in MESSAGES
        assert result.fix_key is None or result.fix_key in MESSAGES
        assert canary not in result.model_dump_json()


def test_media_bucket_never_prints_a_bucket_value(canary: str):
    from feedhelm_mcp.credentials.provider import SECRET_ENV_VARS, CredentialProvider
    from feedhelm_mcp.publish.bucket import load_bucket_config
    from feedhelm_mcp.redact.redactor import Redactor

    values = {
        "s3_access_key_id": canary + "-a",
        "s3_secret_access_key": canary + "-s",
        "s3_endpoint": "https://" + canary.lower() + ".store.example.test",
        "s3_bucket": canary + "-b",
        "media_public_base_url": "https://" + canary.lower() + ".media.example.test",
    }
    env = {SECRET_ENV_VARS[n]: v for n, v in values.items()}  # type: ignore[index]
    status, config = load_bucket_config(CredentialProvider(Redactor(), env_file=None, environ=env))
    assert config is not None
    result = check_media_bucket(status, extra_installed=True)
    rendered = result.model_dump_json() + " ".join(t(result.message_key, "en") for _ in range(1))
    assert canary not in rendered and canary.lower() not in rendered


def _settings(*caps: str):
    return load_settings(overrides={"write_capabilities": list(caps)}).settings


def test_write_state_with_nothing_enabled_is_unchanged():
    for result in (check_write_state(), check_write_state(_settings())):
        assert result.status is CheckStatus.INFO and result.message_key == "doctor.write_state.off"
        assert result.note_keys == ()


def test_write_state_lists_capabilities_and_says_unverified_for_delete_and_toggle():
    result = check_write_state(_settings("publish", "delete", "comments"))
    assert result.status is CheckStatus.INFO and result.message_key == "doctor.write_state.on"
    assert result.fields == {"capabilities": "publish,delete,comments"}
    assert result.note_keys == (
        "doctor.write_state.delete_unverified",
        "doctor.write_state.comment_toggle_unverified",
        "doctor.write_state.comment_moderation_unverified",
    )
    for key in result.note_keys:
        assert MESSAGES[key]["en"].startswith("UNVERIFIED") and MESSAGES[key]["pt-BR"].startswith(
            "NÃO VERIFICADO"
        )
    assert "instagram_manage_contents" in MESSAGES["doctor.write_state.delete_unverified"]["en"]
    assert "Facebook" in MESSAGES["doctor.write_state.delete_unverified"]["en"]
    assert "Instagram app" in MESSAGES["doctor.write_state.delete_unverified"]["en"]


def test_write_state_only_the_enabled_notes_appear():
    assert check_write_state(_settings("publish")).note_keys == ()
    assert check_write_state(_settings("delete")).note_keys == ("doctor.write_state.delete_unverified",)
    assert check_write_state(_settings("comments")).note_keys == (
        "doctor.write_state.comment_toggle_unverified",
        "doctor.write_state.comment_moderation_unverified",
    )
    assert check_write_state(_settings("messages")).note_keys == ("doctor.write_state.messages_unverified",)
    assert check_write_state(_settings("publish")).fields == {"capabilities": "publish"}


def test_write_state_texts_exist_in_both_languages():
    for key in (
        "doctor.write_state.on",
        "doctor.write_state.delete_unverified",
        "doctor.write_state.comment_toggle_unverified",
    ):
        assert MESSAGES[key]["en"] and MESSAGES[key]["pt-BR"]


# --- model rules ---


def test_check_result_is_frozen_and_strict():
    result = check_write_state()
    with pytest.raises(ValidationError):
        result.status = CheckStatus.FAIL  # type: ignore[misc]
    with pytest.raises(ValidationError):
        CheckResult(id="x", status=CheckStatus.PASS, message_key="doctor.x.y", extra_field=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        CheckResult(id="x", status=CheckStatus.PASS, message_key="doctor.x.y", fields={"a": ["list"]})  # type: ignore[dict-item]


def test_report_exit_code():
    ok = DoctorReport(checks=[check_write_state(), check_media_bucket()])
    assert ok.exit_code == 0
    bad = DoctorReport(checks=[check_write_state(), check_ig_account_id(None)])
    assert bad.exit_code == 1
    warn_only = DoctorReport(checks=[check_api_version("v25.0", None)])
    assert warn_only.exit_code == 0


def test_every_message_and_fix_key_exists_in_catalog(canary: str):
    results = [
        check_env_permissions(0o100644, is_windows=False),
        check_env_permissions(0o100600, is_windows=False),
        check_env_permissions(None, is_windows=False),
        check_access_token(None, _presence(), "no_backend"),
        check_access_token(_lookup(canary), _presence(env=True, keyring=True), "available"),
        check_access_token(_lookup(canary), _presence(env=True), "available"),
        check_app_credentials(None, None),
        check_app_credentials("1", _lookup("s")),
        check_ig_account_id(None),
        check_ig_account_id("1"),
        check_api_version("v25.0", None),
        check_api_version("v27.0", None),
        check_api_version("v28.0", None),
        check_api_version("v26.0", "v27.0"),
        check_usage(_usage(90)),
        check_usage(_usage(1)),
        check_usage(None),
        check_write_state(),
        check_write_state(_settings("publish", "delete", "comments")),
        check_approval_mode("auto"),
        check_approval_mode("confirm"),
        check_media_bucket(),
        check_media_bucket(BucketStatus(status="partial", missing=("s3_bucket",)), extra_installed=True),
        check_media_bucket(BucketStatus(status="invalid_base_url", missing=()), extra_installed=True),
        check_media_bucket(BucketStatus(status="configured", missing=()), extra_installed=True),
        check_media_bucket(BucketStatus(status="configured", missing=()), extra_installed=False),
        check_media_bucket(
            BucketStatus(status="configured", missing=()), extra_installed=True, base_is_r2_dev=True
        ),
    ]
    for result in results:
        assert result.message_key in MESSAGES, result.message_key
        if result.fix_key:
            assert result.fix_key in MESSAGES, result.fix_key


def test_canary_never_appears_in_any_result(canary: str, meta_like_canary: str, tmp_path: Path):
    results = [
        check_access_token(_lookup(meta_like_canary), _presence(env=True, keyring=True), "available"),
        check_app_credentials("123", _lookup(canary)),
        check_config_sources(load_settings(env_file=tmp_path / "none.env")),
    ]
    dumped = json.dumps([r.model_dump(mode="json") for r in results])
    assert canary not in dumped and meta_like_canary not in dumped


# --- permissions (03-10): read tools need comments, insights and publishing permissions ---

FB_PAGES = ("pages_read_engagement", "pages_show_list")
FB_TOOLS = (
    "instagram_manage_comments",
    "instagram_manage_insights",
    "instagram_content_publish",
    "instagram_manage_messages",
)
IG_TOOLS = (
    "instagram_business_manage_comments",
    "instagram_business_manage_insights",
    "instagram_business_content_publish",
    "instagram_business_manage_messages",
)


def test_read_tool_permission_table_pairs_names():
    assert [(p[0], p[1]) for p in READ_TOOL_PERMISSIONS] == [
        ("instagram_manage_comments", "instagram_business_manage_comments"),
        ("instagram_manage_insights", "instagram_business_manage_insights"),
        ("instagram_content_publish", "instagram_business_content_publish"),
        ("instagram_manage_messages", "instagram_business_manage_messages"),
    ]


def test_permissions_all_present_pass():
    result = check_permissions(["instagram_basic", *FB_PAGES, *FB_TOOLS])
    assert result.status is CheckStatus.PASS
    assert result.message_key == "doctor.permissions.pass"


def test_permissions_missing_comments_warns_with_tool():
    scopes = ["instagram_basic", *FB_PAGES, "instagram_manage_insights", "instagram_content_publish"]
    result = check_permissions(scopes)
    assert result.status is CheckStatus.WARN
    assert result.message_key == "doctor.permissions.warn_read_tools"
    missing = str(result.fields["missing_read"])
    assert "instagram_manage_comments" in missing and "comments" in missing
    assert "instagram_manage_insights" not in missing


def test_permissions_instagram_login_uses_business_names():
    result = check_permissions(["instagram_business_basic", "instagram_business_manage_insights"])
    assert result.status is CheckStatus.WARN
    assert result.message_key == "doctor.permissions.warn_read_tools"
    missing = str(result.fields["missing_read"])
    assert "instagram_business_manage_comments" in missing
    assert "instagram_business_content_publish" in missing
    assert "instagram_manage_" not in missing and "instagram_content_publish" not in missing


def test_permissions_instagram_login_all_present_pass():
    assert check_permissions(["instagram_business_basic", *IG_TOOLS]).status is CheckStatus.PASS


def test_permissions_pages_and_tools_missing_warn_both():
    result = check_permissions(["instagram_basic"])
    assert result.status is CheckStatus.WARN
    assert result.message_key == "doctor.permissions.warn_both"
    assert "pages_show_list" in str(result.fields["missing"])
    assert "instagram_manage_comments" in str(result.fields["missing_read"])


def test_permissions_pages_only_keeps_old_warn():
    result = check_permissions(["instagram_basic", *FB_TOOLS])
    assert result.status is CheckStatus.WARN
    assert result.message_key == "doctor.permissions.warn"
    assert "missing_read" not in result.fields


def test_permissions_no_read_permission_still_fails():
    result = check_permissions(["pages_show_list", *FB_TOOLS])
    assert result.status is CheckStatus.FAIL


def test_old_not_needed_now_text_is_gone():
    assert "doctor.permissions.info" not in MESSAGES
    assert not any("not needed now" in v["en"] for v in MESSAGES.values())


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_rendered_warn_read_tools_is_plain(lang: str):
    from feedhelm_mcp.cli.doctor import render_doctor

    result = check_permissions(["instagram_basic", *FB_PAGES, "instagram_manage_insights"])
    text = "\n".join(render_doctor(DoctorReport(checks=[result]), lang))  # type: ignore[arg-type]
    assert "instagram_manage_comments" in text
    assert "{" not in text and "}" not in text
    if lang == "en":
        assert "Some read tools will not work yet" in text
        assert "comments" in text
    else:
        assert "comentários" in text
        assert "will not work" not in text


def test_permissions_missing_messages_reports_messages_area_on_both_logins():
    fb = [s for s in ("instagram_basic", *FB_PAGES, *FB_TOOLS) if s != "instagram_manage_messages"]
    result = check_permissions(fb)
    assert "instagram_manage_messages=messages" in str(result.fields["missing_read"])
    ig = [s for s in ("instagram_business_basic", *IG_TOOLS) if s != "instagram_business_manage_messages"]
    result = check_permissions(ig)
    assert "instagram_business_manage_messages=messages" in str(result.fields["missing_read"])
    assert check_permissions(["instagram_basic", *FB_PAGES, *FB_TOOLS]).status is CheckStatus.PASS


def test_messages_note_names_the_switch_the_two_read_tools_and_the_tester_account():
    assert check_write_state(_settings("messages")).note_keys == ("doctor.write_state.messages_unverified",)
    assert check_write_state(_settings("publish", "delete")).note_keys == (
        "doctor.write_state.delete_unverified",
    )
    en = MESSAGES["doctor.write_state.messages_unverified"]["en"]
    pt = MESSAGES["doctor.write_state.messages_unverified"]["pt-BR"]
    assert en.startswith("UNVERIFIED") and pt.startswith("NÃO VERIFICADO")
    for phrase in ("Allow access to messages", "Connected tools", "Advanced Access", "role", "reading"):
        assert phrase in en, phrase
    assert "Permitir acesso às mensagens" in pt and "Ferramentas conectadas" in pt and "Acesso Avançado" in pt
    assert MESSAGES["doctor.write_state.comment_moderation_unverified"]["en"].startswith("UNVERIFIED")
    assert MESSAGES["doctor.write_state.comment_moderation_unverified"]["pt-BR"].startswith("NÃO VERIFICADO")


def test_doctor_comment_wording_follows_the_verified_matrix() -> None:
    from feedhelm_mcp.safety.verified import row_for

    for tool, date in (
        ("reply_to_comment", "2026-11-23"),
        ("set_comment_hidden", "2026-11-24"),
        ("delete_comment", "2026-11-26"),
    ):
        row = row_for(tool)
        assert row.outcome == "works" and row.date == date
        for key in ("doctor.write_state.comment_moderation_unverified", "limits.comment_moderation_live"):
            assert date in MESSAGES[key]["en"] and date in MESSAGES[key]["pt-BR"], (key, date)
    for key in ("doctor.write_state.comment_moderation_unverified", "limits.comment_moderation_live"):
        for lang in ("en", "pt-BR"):
            assert "never tried live on a real account" not in MESSAGES[key][lang]
            assert "deleting comments and" not in MESSAGES[key][lang]


# --- scheduler (Phase 8) ---

from dataclasses import replace as _replace  # noqa: E402

from feedhelm_mcp.scheduling.status import RunnerStatus  # noqa: E402

_SCHED_NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
_SCHED_SETTINGS = load_settings(overrides={"write_capabilities": ["publish"]}).settings
_GOOD = RunnerStatus(
    platform_supported=True,
    installed=True,
    loaded=True,
    program_exists=True,
    last_tick_at=_SCHED_NOW.timestamp() - 120,
    halted_reason=None,
    blocked_until=None,
)


def test_scheduler_is_skipped_when_publish_is_off_or_there_is_no_status():
    off = load_settings().settings
    assert check_scheduler(off, _GOOD, _SCHED_NOW).message_key == "doctor.scheduler.not_used"
    assert check_scheduler(off, _GOOD, _SCHED_NOW).status is CheckStatus.SKIP
    assert check_scheduler(_SCHED_SETTINGS, None, _SCHED_NOW).message_key == "doctor.scheduler.not_used"


def test_scheduler_on_another_system_is_information_not_a_failure():
    status = _replace(_GOOD, platform_supported=False, installed=False)
    result = check_scheduler(_SCHED_SETTINGS, status, _SCHED_NOW)
    assert result.status is CheckStatus.INFO and result.message_key == "doctor.scheduler.not_available_here"


def test_scheduler_passes_when_installed_loaded_and_recent():
    result = check_scheduler(_SCHED_SETTINGS, _GOOD, _SCHED_NOW)
    assert result.status is CheckStatus.PASS and result.message_key == "doctor.scheduler.pass"
    assert result.fields == {"minutes": 2}


def test_scheduler_warns_with_a_fix_when_not_installed():
    result = check_scheduler(_SCHED_SETTINGS, _replace(_GOOD, installed=False, loaded=None), _SCHED_NOW)
    assert result.status is CheckStatus.WARN and result.message_key == "doctor.scheduler.not_installed"
    assert result.fix_key == "doctor.fix.scheduler_install"


def test_scheduler_warns_when_switched_off_in_login_items():
    result = check_scheduler(_SCHED_SETTINGS, _replace(_GOOD, loaded=False), _SCHED_NOW)
    assert result.status is CheckStatus.WARN and result.message_key == "doctor.scheduler.not_loaded"
    assert result.fix_key == "doctor.fix.scheduler_login_items"


def test_scheduler_warns_when_the_program_is_missing():
    result = check_scheduler(_SCHED_SETTINGS, _replace(_GOOD, program_exists=False), _SCHED_NOW)
    assert result.status is CheckStatus.WARN and result.message_key == "doctor.scheduler.program_missing"
    assert result.fix_key == "doctor.fix.scheduler_install"


def test_scheduler_warns_when_the_helper_has_not_checked_in():
    stale = _replace(_GOOD, last_tick_at=_SCHED_NOW.timestamp() - 3600)
    never = _replace(_GOOD, last_tick_at=None)
    for status in (stale, never):
        result = check_scheduler(_SCHED_SETTINGS, status, _SCHED_NOW)
        assert result.status is CheckStatus.WARN and result.message_key == "doctor.scheduler.stale"


def test_scheduler_fails_after_an_account_lock_and_says_how_to_resume():
    result = check_scheduler(_SCHED_SETTINGS, _replace(_GOOD, halted_reason="account_locked"), _SCHED_NOW)
    assert result.status is CheckStatus.FAIL and result.message_key == "doctor.scheduler.halted"
    assert result.fix_key == "fix.account_locked" and result.note_keys == ("doctor.scheduler.resume_note",)


def test_scheduler_messages_exist_in_both_languages():
    keys = [
        "doctor.scheduler.pass",
        "doctor.scheduler.not_used",
        "doctor.scheduler.not_available_here",
        "doctor.scheduler.not_installed",
        "doctor.scheduler.not_loaded",
        "doctor.scheduler.program_missing",
        "doctor.scheduler.stale",
        "doctor.scheduler.halted",
        "doctor.scheduler.resume_note",
        "doctor.fix.scheduler_install",
        "doctor.fix.scheduler_login_items",
    ]
    for key in keys:
        assert key in MESSAGES and t(key, "en") != key and t(key, "pt-BR") != key


# --- time zone (Phase 8 live finding) ---


def _tz_settings(timezone, caps=("publish",)):
    from feedhelm_mcp.config.settings import load_settings

    return load_settings(overrides={"write_capabilities": list(caps), "timezone": timezone}).settings


def test_timezone_warns_when_utc_but_the_computer_is_elsewhere():
    from feedhelm_mcp.services.doctor import check_timezone

    for configured in (None, "UTC"):
        result = check_timezone(_tz_settings(configured), "America/Sao_Paulo")
        assert result.status is CheckStatus.WARN
        assert result.message_key == "doctor.timezone.utc_but_local_differs"
        assert result.fields == {"zone": "America/Sao_Paulo"}
        assert result.fix_key == "doctor.fix.timezone"


def test_timezone_is_quiet_when_saved_utc_machine_or_publish_off():
    from feedhelm_mcp.services.doctor import check_timezone

    assert check_timezone(_tz_settings("America/Sao_Paulo"), "America/Sao_Paulo").status is CheckStatus.PASS
    assert check_timezone(_tz_settings(None), "Etc/UTC").status is CheckStatus.INFO
    assert check_timezone(_tz_settings(None), None).status is CheckStatus.INFO
    assert check_timezone(_tz_settings(None, caps=()), "America/Sao_Paulo").status is CheckStatus.SKIP

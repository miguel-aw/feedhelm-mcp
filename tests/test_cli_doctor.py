"""Doctor CLI: checklist rendering with localized fixes, and the command end to end on the fake Graph."""

import os
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.cli.doctor import render_doctor
from feedhelm_mcp.i18n.catalog import KEY_PATTERN, Lang, t
from feedhelm_mcp.services.doctor import CheckResult, CheckStatus, DoctorReport
from tests.fakes.clock import FakeClock
from tests.fakes.graph_fixtures import (
    debug_token_payload,
    error_body,
    ig_account_payload,
    publishing_limit_payload,
)

APP_ID = "1234567890"
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
ALL_SCOPES = (
    "instagram_basic",
    "pages_read_engagement",
    "pages_show_list",
    "instagram_content_publish",
    "instagram_manage_comments",
    "instagram_manage_insights",
)
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def _report(*checks: CheckResult) -> DoctorReport:
    return DoctorReport(checks=list(checks))


def _fail(check_id: str, fix: str, details: str | None = None, **fields: str | int) -> CheckResult:
    return CheckResult(
        id=check_id,
        status=CheckStatus.FAIL,
        message_key=f"doctor.{check_id}.fail",
        fields=dict(fields),
        fix_key=fix,
        support_details=details,
    )


def _joined(report: DoctorReport, lang: Lang) -> str:
    return "\n".join(render_doctor(report, lang))


# --- renderer ---


def test_status_labels_and_summary_en():
    report = _report(
        CheckResult(id="write_state", status=CheckStatus.INFO, message_key="doctor.write_state.off"),
        CheckResult(
            id="media_bucket", status=CheckStatus.SKIP, message_key="doctor.media_bucket.not_configured"
        ),
        CheckResult(
            id="usage", status=CheckStatus.WARN, message_key="doctor.usage.warn", fields={"percent": 80}
        ),
        _fail("token", "fix.token_invalid", "code 190/463"),
        _fail("account", "fix.account_locked"),
    )
    lines = render_doctor(report, "en")
    labels = [ln.split("]")[0] + "]" for ln in lines if ln.startswith("[")]
    assert labels == ["[INFO]", "[SKIPPED]", "[WARNING]", "[PROBLEM]", "[PROBLEM]"]
    assert lines[-1] == "2 problems, 1 warning"


def test_status_labels_pt():
    report = _report(
        CheckResult(
            id="usage", status=CheckStatus.WARN, message_key="doctor.usage.warn", fields={"percent": 80}
        ),
        CheckResult(
            id="media_bucket", status=CheckStatus.SKIP, message_key="doctor.media_bucket.not_configured"
        ),
        _fail("token", "fix.token_invalid"),
    )
    text = _joined(report, "pt-BR")
    assert "[ATENÇÃO]" in text and "[PULADO]" in text and "[PROBLEMA]" in text
    assert text.splitlines()[-1] == "1 problema, 1 atenção"


def test_all_good_line():
    report = _report(
        CheckResult(id="write_state", status=CheckStatus.INFO, message_key="doctor.write_state.off")
    )
    assert render_doctor(report, "en")[-1] == t("doctor.all_good", "en")
    assert t("doctor.all_good", "pt-BR") in render_doctor(report, "pt-BR")


def test_fix_and_support_lines_follow_the_check():
    report = _report(_fail("token", "fix.token_invalid", "code 190/463"))
    lines = render_doctor(report, "en")
    i = next(n for n, ln in enumerate(lines) if ln.startswith("[PROBLEM]"))
    assert lines[i + 1].startswith("  How to fix: ")
    assert lines[i + 2] == "  Details for support: code 190/463"


def test_fix_token_expired_en():
    assert t("fix.token_invalid", "en") in _joined(_report(_fail("token", "fix.token_invalid")), "en")


def test_fix_token_expired_pt():
    text = _joined(_report(_fail("token", "fix.token_invalid")), "pt-BR")
    assert t("fix.token_invalid", "pt-BR") in text and "Como resolver:" in text


def test_fix_account_locked_en():
    text = _joined(_report(_fail("token", "fix.account_locked", "code 200/5258005")), "en")
    assert "developers.facebook.com/r/user/error" in text and "Confirm account" in text


def test_fix_account_locked_pt():
    text = _joined(_report(_fail("token", "fix.account_locked")), "pt-BR")
    assert "developers.facebook.com/r/user/error" in text and "Confirmar conta" in text


def test_fix_missing_permission_en():
    report = _report(_fail("permissions", "fix.permission_missing", permission="instagram_basic"))
    assert "(instagram_basic)" in _joined(report, "en")


def test_fix_missing_permission_pt():
    report = _report(_fail("permissions", "fix.permission_missing", permission="instagram_basic"))
    assert "(instagram_basic)" in _joined(report, "pt-BR")


def test_fix_rate_limit_shows_minutes():
    text = _joined(_report(_fail("account", "fix.rate_limited", minutes=12)), "en")
    assert "12 minutes" in text


def test_fix_env_permissions_shows_file_name():
    report = _report(
        CheckResult(
            id="env_permissions",
            status=CheckStatus.WARN,
            message_key="doctor.env_permissions.warn",
            fields={"file": "x.env"},
            fix_key="doctor.fix.env_permissions",
        )
    )
    text = _joined(report, "en")
    assert "chmod 600 x.env" in text and "x.env can be read by other people" in text


def test_config_sources_one_compact_line():
    report = _report(
        CheckResult(
            id="config_sources",
            status=CheckStatus.PASS,
            message_key="doctor.config_sources.pass",
            fields={"graph_version": "default", "app_id": "dotenv", "config_file": "c.toml"},
        )
    )
    lines = render_doctor(report, "en")
    row = next(ln for ln in lines if ln.startswith("[OK]"))
    assert "graph_version: default" in row and "app_id: .env file" in row
    assert "c.toml" not in row


def test_source_names_localized_in_access_token_line():
    report = _report(
        CheckResult(
            id="access_token",
            status=CheckStatus.WARN,
            message_key="doctor.access_token.shadowed",
            fields={"source": "env", "shadowed": "keyring"},
        )
    )
    assert "environment variable" in _joined(report, "en")
    assert "system keychain" in _joined(report, "en")
    assert "chaveiro do sistema" in _joined(report, "pt-BR")


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_no_raw_keys_or_placeholders(lang: Lang):
    report = _report(
        CheckResult(
            id="usage", status=CheckStatus.WARN, message_key="doctor.usage.warn", fields={"percent": 80}
        ),
        _fail("account", "fix.rate_limited"),
        _fail("permissions", "fix.permission_missing"),
        _fail("token", "fix.token_missing"),
    )
    for line in render_doctor(report, lang):
        assert not KEY_PATTERN.match(line.strip())
        assert not PLACEHOLDER.search(line), line


# --- command end to end ---


@pytest.fixture(autouse=True)
def _frozen_runtime(monkeypatch: pytest.MonkeyPatch, fake_clock: FakeClock) -> None:
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.CLOCK", fake_clock.now)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.SLEEP", fake_clock.sleep)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.NOW", lambda: NOW)


def _env_file(tmp_path: Path, *, mode: int = 0o600, ig_id: str | None = IG_ID) -> Path:
    lines = [f"FEEDHELM_APP_ID={APP_ID}"]
    if ig_id is not None:
        lines.append(f"FEEDHELM_IG_USER_ID={ig_id}")
    path = tmp_path / "t.env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(path, mode)
    return path


def _creds(monkeypatch: pytest.MonkeyPatch, token: str | None, secret: str | None) -> None:
    if token is not None:
        monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", token)
    if secret is not None:
        monkeypatch.setenv("FEEDHELM_APP_SECRET", secret)


def _graph(fake_graph: respx.MockRouter, **kw: object) -> tuple[respx.Route, respx.Route, respx.Route]:
    debug_kw = {"scopes": ALL_SCOPES, **kw}
    debug = fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(**debug_kw))  # type: ignore[arg-type]
    account = fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    quota = fake_graph.get(f"/v27.0/{IG_ID}/content_publishing_limit").respond(
        200, json=publishing_limit_payload(2)
    )
    return debug, account, quota


def _run(tmp_path: Path, *extra: str, **env_kw: object) -> int:
    lang = [] if "--lang" in extra else ["--lang", "en"]
    return cli_main.main(["doctor", "--env-file", str(_env_file(tmp_path, **env_kw)), *lang, *extra])  # type: ignore[arg-type]


def _no_leaks(capsys: pytest.CaptureFixture[str], *secrets: str) -> tuple[str, str]:
    out, err = capsys.readouterr()
    for secret in secrets:
        assert secret not in out and secret not in err
    for line in (out + err).splitlines():
        assert not KEY_PATTERN.match(line.strip())
        assert not PLACEHOLDER.search(line), line
    return out, err


def test_all_good_exit_0(fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    assert _run(tmp_path) == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert sum(1 for ln in out.splitlines() if ln.startswith("[")) == 18
    assert "[PROBLEM]" not in out
    assert str(tmp_path) not in out
    assert len(fake_graph.calls) == 3


def test_world_readable_env_file_warns_with_file_name_only(
    fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary
):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    assert _run(tmp_path, mode=0o644) == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "chmod 600 t.env" in out
    assert str(tmp_path) not in out


def test_expired_token_exit_1_skips_account(
    fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary
):
    _creds(monkeypatch, meta_like_canary, canary)
    err = {"code": 190, "message": "expired", "subcode": 463}
    _, account, quota = _graph(fake_graph, is_valid=False, error=err)
    assert _run(tmp_path) == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert t("fix.token_invalid", "en") in out
    assert "Skipped: fix the access token first" in out
    assert account.call_count == 0 and quota.call_count == 0


def test_account_lock_exit_1_one_call(fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    fake_graph.get("/v27.0/debug_token").respond(400, json=error_body(200, 5258005, message="locked"))
    assert _run(tmp_path) == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "Confirm account" in out and "code 200/5258005" in out
    assert len(fake_graph.calls) == 1


def test_missing_permission_renders_fix(fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph, scopes=("pages_show_list",))
    assert _run(tmp_path) == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "(instagram_basic)" in out


def test_no_token_exit_1_no_calls(fake_graph, monkeypatch, tmp_path, capsys, canary):
    _creds(monkeypatch, None, canary)
    assert _run(tmp_path) == 1
    out, _ = _no_leaks(capsys, canary)
    assert "feedhelm credentials set token" in out
    assert len(fake_graph.calls) == 0


def test_pt_br_labels(fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    assert _run(tmp_path, "--lang", "pt-BR") == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "[PULADO]" in out and "[SKIPPED]" not in out


def test_invalid_config_exit_2(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("FEEDHELM_APP_ID", "not-digits")
    assert cli_main.main(["doctor", "--env-file", str(tmp_path / "none.env")]) == 2
    _, err = capsys.readouterr()
    assert err.strip() and not KEY_PATTERN.match(err.strip())


def test_echoing_error_body_never_leaks(fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    fake_graph.get("/v27.0/debug_token").respond(
        400, json=error_body(190, 463, message=f"bad {meta_like_canary} {canary}")
    )
    assert _run(tmp_path) == 1
    _no_leaks(capsys, canary, meta_like_canary)


def test_shadowed_keychain_value_is_flagged(
    fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary
):
    import keyring

    keyring.set_password("feedhelm", "access_token", "OLD-" + canary)
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    assert _run(tmp_path) == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "hidden by it" in out or "escondido" in out
    assert "OLD-" not in out


def test_doctor_help_has_no_secret_flags(capsys):
    with pytest.raises(SystemExit) as exc:
        cli_main.build_parser().parse_args(["doctor", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out.lower()
    assert "token" not in out.replace("access token", "") and "secret" not in out


def test_render_shows_the_unverified_notes_under_the_write_state():
    from feedhelm_mcp.config.settings import load_settings
    from feedhelm_mcp.services.doctor import DoctorReport, check_write_state

    settings = load_settings(overrides={"write_capabilities": ["delete", "comments"]}).settings
    report = DoctorReport(checks=[check_write_state(settings)])
    text = "\n".join(render_doctor(report, "en"))
    assert "delete" in text and "UNVERIFIED" in text and "instagram_manage_contents" in text
    pt = "\n".join(render_doctor(report, "pt-BR"))
    assert "NÃO VERIFICADO" in pt


def _publish_config(tmp_path: Path) -> Path:
    path = tmp_path / "publish.toml"
    path.write_text('write_capabilities = ["publish"]\n', encoding="utf-8")
    return path


def test_the_scheduler_line_uses_the_runner_probe_when_publish_is_on(
    fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary
):
    from feedhelm_mcp.scheduling.status import RunnerStatus

    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    asked: list[tuple[object, ...]] = []
    status = RunnerStatus(True, True, False, True, NOW.timestamp() - 30, None, None)

    def probe(*args: object) -> RunnerStatus:
        asked.append(args)
        return status

    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", probe)
    assert _run(tmp_path, "--config", str(_publish_config(tmp_path))) == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert len(asked) == 1
    assert t("doctor.scheduler.not_loaded", "en") in out
    assert "Login Items" in out
    assert len(fake_graph.calls) == 3


def test_the_probe_is_not_asked_when_publish_is_off(
    fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary
):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)

    def boom(*args: object) -> None:
        raise AssertionError("the helper must not be probed when publish is off")

    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", boom)
    assert _run(tmp_path) == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert t("doctor.scheduler.not_used", "en") in out


def test_a_lock_stop_of_the_helper_is_a_problem_with_the_resume_note(
    fake_graph, monkeypatch, tmp_path, capsys, canary, meta_like_canary
):
    from feedhelm_mcp.scheduling.status import RunnerStatus

    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    status = RunnerStatus(True, True, True, True, NOW.timestamp() - 30, "account_locked", None)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", lambda *a: status)
    assert _run(tmp_path, "--config", str(_publish_config(tmp_path))) == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert t("doctor.scheduler.halted", "en") in out and t("doctor.scheduler.resume_note", "en") in out

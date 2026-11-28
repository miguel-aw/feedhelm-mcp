"""feedhelm verify: localized output, exit codes, no secret anywhere."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import respx

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.i18n.catalog import KEY_PATTERN
from tests.fakes.clock import FakeClock
from tests.fakes.graph_fixtures import debug_token_payload, error_body, ig_account_payload

APP_ID = "1234567890"
IG_ID = "1784000000"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _frozen_runtime(monkeypatch: pytest.MonkeyPatch, fake_clock: FakeClock) -> None:
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.CLOCK", fake_clock.now)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.SLEEP", fake_clock.sleep)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.NOW", lambda: NOW)


def _env_file(tmp_path: Path, *, app_id: str | None = APP_ID, ig_id: str | None = IG_ID) -> Path:
    lines = []
    if app_id is not None:
        lines.append(f"FEEDHELM_APP_ID={app_id}")
    if ig_id is not None:
        lines.append(f"FEEDHELM_IG_USER_ID={ig_id}")
    path = tmp_path / "t.env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _creds(monkeypatch: pytest.MonkeyPatch, token: str | None, secret: str | None) -> None:
    if token is not None:
        monkeypatch.setenv("FEEDHELM_ACCESS_TOKEN", token)
    if secret is not None:
        monkeypatch.setenv("FEEDHELM_APP_SECRET", secret)


def _graph(fake_graph: respx.MockRouter, **kw: object) -> tuple[respx.Route, respx.Route]:
    debug = fake_graph.get("/v27.0/debug_token").respond(200, json=debug_token_payload(**kw))  # type: ignore[arg-type]
    account = fake_graph.get(f"/v27.0/{IG_ID}").respond(200, json=ig_account_payload())
    return debug, account


def _run(tmp_path: Path, *extra: str, **env_file_kw: object) -> int:
    return cli_main.main(["verify", "--env-file", str(_env_file(tmp_path, **env_file_kw)), *extra])  # type: ignore[arg-type]


def _no_leaks(capsys: pytest.CaptureFixture[str], *secrets: str) -> tuple[str, str]:
    out, err = capsys.readouterr()
    for secret in secrets:
        assert secret not in out and secret not in err
    for line in (out + err).splitlines():
        assert not KEY_PATTERN.match(line.strip())
    return out, err


def test_ok_english(monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    assert _run(tmp_path, "--lang", "en") == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "valid" in out and "never expires" in out
    assert "instagram_basic" in out and APP_ID in out
    assert "example_account" in out and "environment variable" in out


def test_ok_portuguese(monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    assert _run(tmp_path, "--lang", "pt-BR") == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "nunca expira" in out and "Permissões" in out


def test_expiring_token_shows_days(monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph, expires_at=int((NOW + timedelta(days=10)).timestamp()))
    assert _run(tmp_path, "--lang", "en") == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "2026-11-30" in out and "10 days left" in out
    assert _run(tmp_path, "--lang", "pt-BR") == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "faltam 10 dias" in out


def test_expired_token_prints_fix_and_details(
    monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary
):
    _creds(monkeypatch, meta_like_canary, canary)
    _, account = _graph(fake_graph, is_valid=False, error={"code": 190, "message": "expired", "subcode": 463})
    assert _run(tmp_path, "--lang", "en") == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "expired or was revoked" in out
    assert "Details for support: code 190/463" in out
    assert account.call_count == 0


def test_graph_error_shows_mapped_fix(monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    fake_graph.get("/v27.0/debug_token").respond(400, json=error_body(200, 5258005))
    assert _run(tmp_path, "--lang", "pt-BR") == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "Confirmar conta" in out


def test_missing_items_no_network(monkeypatch, fake_graph, tmp_path, capsys, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, None)
    assert _run(tmp_path, "--lang", "en", ig_id=None) == 1
    out, _ = _no_leaks(capsys, meta_like_canary)
    assert "credentials set app-secret" in out
    assert "FEEDHELM_IG_USER_ID" in out
    assert len(fake_graph.calls) == 0


def test_missing_token(monkeypatch, fake_graph, tmp_path, capsys, canary):
    _creds(monkeypatch, None, canary)
    assert _run(tmp_path, "--lang", "en") == 1
    out, _ = _no_leaks(capsys, canary)
    assert "credentials set token" in out
    assert len(fake_graph.calls) == 0


def test_invalid_config_exits_2_without_value(
    monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary
):
    _creds(monkeypatch, meta_like_canary, canary)
    code = _run(tmp_path, "--lang", "en", app_id="abc")
    assert code == 2
    out, err = _no_leaks(capsys, canary, meta_like_canary)
    assert "app_id" in out + err
    assert "abc" not in out + err
    assert len(fake_graph.calls) == 0


def test_app_id_mismatch(monkeypatch, fake_graph, tmp_path, capsys, canary, meta_like_canary):
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph, app_id="999")
    assert _run(tmp_path, "--lang", "en") == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert "different app" in out


def test_no_real_sleep_and_secret_flag_guard():
    # The autouse fixture replaces SLEEP and CLOCK; the Phase 1 flag guard still passes.
    from tests.test_cli_main import test_no_token_or_secret_flags

    test_no_token_or_secret_flags()


def test_cmd_verify_is_coroutine():
    import inspect

    from feedhelm_mcp.cli.verify import cmd_verify

    assert inspect.iscoroutinefunction(cmd_verify)

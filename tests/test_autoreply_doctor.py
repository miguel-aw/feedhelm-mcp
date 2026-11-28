"""The autoreply doctor check and the server_status line: every state shown, with a plain fix, no leaks."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.autoreply import lifecycle
from feedhelm_mcp.autoreply.digest import DigestCounts
from feedhelm_mcp.autoreply.paths import autoreply_dir, db_path, rules_path
from feedhelm_mcp.autoreply.state_keys import KEY_LAST_POLL_AT
from feedhelm_mcp.autoreply.status import AutoreplyStatus, health
from feedhelm_mcp.autoreply.store import StoreLimits
from feedhelm_mcp.cli import runtime
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import Settings, load_settings
from feedhelm_mcp.i18n.catalog import MESSAGES, Lang, t
from feedhelm_mcp.scheduling.status import RunnerStatus
from feedhelm_mcp.services.doctor import CHECK_ORDER, CheckStatus, check_autoreply, run_doctor
from feedhelm_mcp.tools.status import ServerStatus, status_specs
from tests.fakes.hostile import INJECT_FRAG
from tests.test_cli_doctor import _creds, _graph, _no_leaks, _run

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
TS = NOW.timestamp()
COUNTS = DigestCounts(new=4, answered=2, waiting=1, skipped=1)
GOOD = AutoreplyStatus(
    enabled=True,
    paused=False,
    halted=False,
    rules="ok",
    rule_ids=(),
    helper_installed=True,
    last_poll_at=TS - 300,
    poll_interval_seconds=900,
    counts=COUNTS,
)
CASES = [
    ("off", replace(GOOD, enabled=False), CheckStatus.INFO, None),
    ("halted", replace(GOOD, halted=True), CheckStatus.FAIL, "fix.account_locked"),
    (
        "rules_invalid",
        replace(GOOD, rules="invalid", rule_ids=("r1",)),
        CheckStatus.FAIL,
        "doctor.fix.autoreply_rules",
    ),
    ("rules_missing", replace(GOOD, rules="missing"), CheckStatus.WARN, "doctor.fix.autoreply_rules_init"),
    ("no_runner", replace(GOOD, helper_installed=False), CheckStatus.WARN, "doctor.fix.scheduler_install"),
    ("paused", replace(GOOD, paused=True), CheckStatus.WARN, "doctor.fix.autoreply_resume"),
    ("stale", replace(GOOD, last_poll_at=TS - 3 * 900 - 60), CheckStatus.WARN, None),
    ("first_check", replace(GOOD, last_poll_at=None), CheckStatus.INFO, None),
    ("ai_on", replace(GOOD, ai="draft"), CheckStatus.INFO, None),
    ("pass", GOOD, CheckStatus.PASS, None),
]


@pytest.mark.parametrize(("state", "status", "level", "fix"), CASES, ids=[c[0] for c in CASES])
def test_every_state_has_its_key_level_and_fix(
    state: str, status: AutoreplyStatus, level: CheckStatus, fix: str | None
) -> None:
    result = check_autoreply(status, NOW)
    assert health(status, TS) == f"doctor.autoreply.{state}"
    assert result.message_key == f"doctor.autoreply.{state}"
    assert (result.status, result.fix_key) == (level, fix)


def test_no_status_means_not_used_and_a_missing_helper_is_blamed_before_a_stale_poll() -> None:
    result = check_autoreply(None, NOW)
    assert result.status is CheckStatus.SKIP and result.message_key == "doctor.autoreply.not_used"
    gone = replace(GOOD, helper_installed=False, last_poll_at=TS - 10_000)
    assert health(gone, TS) == "doctor.autoreply.no_runner"


def test_a_halt_carries_the_same_fix_and_the_resume_note_as_scheduling() -> None:
    result = check_autoreply(replace(GOOD, halted=True), NOW)
    assert result.fix_key == "fix.account_locked"
    assert result.note_keys == ("doctor.scheduler.resume_note",)


def test_the_pass_message_has_counts_and_minutes() -> None:
    result = check_autoreply(GOOD, NOW)
    assert {k: result.fields[k] for k in ("answered", "waiting", "minutes")} == {
        "answered": 2,
        "waiting": 1,
        "minutes": 5,
    }


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
def test_every_state_message_fix_and_note_exists_in_both_languages_and_differs(lang: Lang) -> None:
    keys: set[str] = set()
    for _, status, _, _ in CASES:
        result = check_autoreply(status, NOW)
        keys |= {result.message_key, *result.note_keys, *([result.fix_key] if result.fix_key else [])}
    keys.add(check_autoreply(None, NOW).message_key)
    for key in keys:
        entry: Any = MESSAGES[key]
        assert entry["en"] and entry[lang]
        if lang == "pt-BR" and key.startswith("doctor.autoreply"):
            assert entry["pt-BR"] != entry["en"], key
        assert "{" not in t(key, lang, answered=1, waiting=1, minutes=1, rules="r1", mode="draft", ids="r1")


def test_autoreply_comes_right_after_scheduler_in_the_check_order() -> None:
    assert CHECK_ORDER.index("autoreply") == CHECK_ORDER.index("scheduler") + 1


async def test_the_default_report_skips_it_and_makes_no_extra_call() -> None:
    report = await run_doctor(_inputs(None), None)
    assert [c.id for c in report.checks] == list(CHECK_ORDER)
    assert report.checks[-1].message_key == "doctor.autoreply.not_used"


def _inputs(status: AutoreplyStatus | None) -> Any:
    from feedhelm_mcp.credentials.provider import SecretPresence
    from feedhelm_mcp.services.doctor import DoctorInputs

    loaded = load_settings()
    return DoctorInputs(
        loaded=loaded,
        token=None,
        app_secret=None,
        token_presence=SecretPresence(env=False, keyring=None, dotenv=False),
        keyring_status="not_checked",
        env_file_mode=None,
        is_windows=False,
        now=NOW,
        autoreply_status=status,
    )


# --- the command: nothing is built while the feature is off ---


def _config(tmp_path: Path, caps: str = '["comments"]') -> Path:
    path = tmp_path / "c.toml"
    path.write_text(f"write_capabilities = {caps}\n", encoding="utf-8")
    return path


def _probe_must_not_run(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    def boom(*args: object) -> RunnerStatus:
        calls.append(1)
        raise AssertionError("the helper must not be probed while auto replies were never turned on")

    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", boom)
    return calls


def test_doctor_with_no_consent_builds_no_status_opens_no_database_and_probes_nothing(
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    calls = _probe_must_not_run(monkeypatch)
    assert _run(tmp_path, "--config", str(_config(tmp_path))) == 0
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert t("doctor.autoreply.not_used", "en") in out
    assert calls == [] and not autoreply_dir(state_dir()).exists()


def _turn_on(tmp_path: Path, settings: Settings, last_poll_age: float | None) -> None:
    limits = StoreLimits.from_settings(settings)
    lifecycle.enable(state_dir(), tmp_path, lambda: TS, limits, "version = 1\n")
    if last_poll_age is not None:
        from feedhelm_mcp.autoreply.store import AutoreplyStore

        store = AutoreplyStore.open(state_dir(), lambda: TS, limits)
        store.kv_set(KEY_LAST_POLL_AT, str(TS - last_poll_age))
        store.close()


def test_doctor_with_consent_shows_the_state_in_both_languages(
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    monkeypatch.setattr(runtime, "NOW", lambda: NOW)
    helper = RunnerStatus(True, True, True, True, TS - 30, None, None)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", lambda *a: helper)
    rules_path(tmp_path).write_text("version = 1\n", encoding="utf-8")
    _turn_on(tmp_path, load_settings().settings, last_poll_age=300)
    for lang in ("en", "pt-BR"):
        assert _run(tmp_path, "--config", str(_config(tmp_path)), "--lang", lang) == 0
        out, _ = _no_leaks(capsys, canary, meta_like_canary)
        assert t("doctor.autoreply.pass", lang, answered=0, waiting=0, minutes=5) in out  # type: ignore[arg-type]
    assert db_path(state_dir()).exists()


def test_a_rules_problem_is_a_failure_that_names_rule_ids_only(
    fake_graph: respx.MockRouter,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    canary: str,
    meta_like_canary: str,
) -> None:
    _creds(monkeypatch, meta_like_canary, canary)
    _graph(fake_graph)
    monkeypatch.setattr(runtime, "NOW", lambda: NOW)
    helper = RunnerStatus(True, True, True, True, TS - 30, None, None)
    monkeypatch.setattr("feedhelm_mcp.cli.runtime.probe_runner_status", lambda *a: helper)
    rules_path(tmp_path).write_text(
        f'version = 1\n[[rule]]\nid = "r1"\nany = ["hi"]\nreplies = ["see https://example.test/{INJECT_FRAG[:6]}"]\n',
        encoding="utf-8",
    )
    _turn_on(tmp_path, load_settings().settings, last_poll_age=300)
    assert _run(tmp_path, "--config", str(_config(tmp_path))) == 1
    out, _ = _no_leaks(capsys, canary, meta_like_canary)
    assert t("doctor.autoreply.rules_invalid", "en", ids="r1") in out
    assert "example.test" not in out and INJECT_FRAG[:6] not in out


# --- server_status ---


async def test_the_status_line_is_shown_only_when_the_callback_has_one() -> None:
    loaded = load_settings(overrides={"write_capabilities": ["comments"]})

    async def line() -> str | None:
        return "auto replies line"

    async def nothing() -> str | None:
        return None

    for callback, expected in ((line, "auto replies line"), (nothing, None), (None, None)):
        spec = status_specs(loaded, "env", "0.1.0", autoreply_line=callback)[0]
        status = await spec.fn()
        assert isinstance(status, ServerStatus) and status.autoreply == expected


def test_the_production_line_exists_only_after_consent(tmp_path: Path) -> None:
    from feedhelm_mcp.compose import build_autoreply_line

    settings = load_settings(overrides={"write_capabilities": ["comments"]}).settings
    helper = RunnerStatus(True, True, True, True, TS - 30, None, None)
    line = build_autoreply_line(
        state_dir=state_dir(),
        config_dir=tmp_path,
        settings=settings,
        clock=lambda: TS,
        runner_status=lambda: helper,
        lang="en",
    )
    assert asyncio.run(line()) is None
    assert not autoreply_dir(state_dir()).exists()
    _turn_on(tmp_path, settings, last_poll_age=120)
    text = asyncio.run(line())
    assert text == t("doctor.autoreply.pass", "en", answered=0, waiting=0, minutes=2)

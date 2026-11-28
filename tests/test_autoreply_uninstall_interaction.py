"""`runner uninstall` and the comment autopilot: nothing deleted, paused, one plain line (AUTO-05)."""

import hashlib
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.killswitch import KEY_ENABLED_AT, paused
from feedhelm_mcp.autoreply.paths import autoreply_dir, db_path, paused_flag_path
from feedhelm_mcp.autoreply.store import AutoreplyStore, StoreLimits
from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.cli import runner as cli_runner
from feedhelm_mcp.cli import setup as cli_setup
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.setup.adapters.fs import RealFs
from feedhelm_mcp.setup.core.launchd_plist import render_plist
from feedhelm_mcp.setup.core.runner_hook import RunnerPlan
from tests.fakes.setup_fakes import FakeCommandRunner, FakeEnvironment, FixedClock

# sha256 of the plist built from PLAN and ENVIRON below (refreshed for the feedhelm rename).
PLIST_GOLDEN = "309b2ee287300497d05984649d9a3b5d38e69d31562181340baed500210b6a87"
PLAN = RunnerPlan(
    program=("/Users/example/bin/feedhelm", "runner", "tick"),
    config_path=Path("/Users/example/.config/feedhelm/config.toml"),
    state_dir=Path("/Users/example/.local/state/feedhelm/runner"),
    log_path=Path("/Users/example/.local/state/feedhelm/runner/runner.log"),
)
ENVIRON = {"HOME": "/Users/example", "SECRET_TOKEN": "must-not-leak"}


@pytest.fixture
def home() -> Path:
    return Path(os.environ["HOME"])


@pytest.fixture
def adapters(monkeypatch: pytest.MonkeyPatch, home: Path) -> Callable[[], None]:
    def _use() -> None:
        env = FakeEnvironment(platform="darwin", home=home, which_table={"feedhelm": "/abs/bin/feedhelm"})
        built = cli_setup.Adapters(
            fs=RealFs(FixedClock()), runner=FakeCommandRunner(), env=env, clock=FixedClock(), input_fn=input
        )
        monkeypatch.setattr(cli_setup, "ADAPTERS", lambda: built)

    return _use


@pytest.fixture(autouse=True)
def _no_terminal(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(cli_runner, "_stdin_isatty", lambda: False)
    yield


def enable_autoreply() -> AutoreplyStore:
    settings = Settings()
    store = AutoreplyStore.open(state_dir(), lambda: 1_800_000_000.0, StoreLimits.from_settings(settings))
    store.kv_set(KEY_ENABLED_AT, "1")
    store.ingest(
        comment_id="18000000100",
        media_id="17920000001",
        ig_user_id="1784000000",
        username_key="fan_one",
        text="thanks",
        commented_at=1_800_000_000.0,
    )
    return store


def test_the_plist_builder_is_unchanged_by_the_phase() -> None:
    assert hashlib.sha256(render_plist(PLAN, ENVIRON)).hexdigest() == PLIST_GOLDEN


def test_uninstall_with_autoreply_enabled_keeps_its_data_pauses_it_and_says_so(
    adapters: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    store = enable_autoreply()
    store.close()
    capsys.readouterr()
    assert cli_main.main(["runner", "uninstall", "--lang", "en"]) == 0
    out = capsys.readouterr().out
    assert t("autoreply.uninstall_note", "en") in out and t("sched.uninstall.done", "en") in out
    assert db_path(state_dir()).is_file()  # the inbox and the consent survive
    assert paused_flag_path(state_dir()).exists()
    reopened = AutoreplyStore.open(state_dir(), lambda: 1.0, StoreLimits.from_settings(Settings()))
    try:
        assert reopened.count_rows() == 1 and reopened.kv_get(KEY_ENABLED_AT) == "1"
        assert paused(state_dir(), reopened, runner_halted=False)
    finally:
        reopened.close()


def test_uninstall_without_autoreply_creates_nothing_and_adds_no_line(
    adapters: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    capsys.readouterr()
    assert cli_main.main(["runner", "uninstall", "--lang", "en"]) == 0
    assert t("autoreply.uninstall_note", "en") not in capsys.readouterr().out
    assert not autoreply_dir(state_dir()).exists()


def test_a_declined_uninstall_leaves_autoreply_running(adapters: Callable[[], None]) -> None:
    adapters()
    cli_main.main(["runner", "install", "--yes", "--lang", "en"])
    enable_autoreply().close()
    # one queued post makes uninstall ask; a no changes nothing
    from feedhelm_mcp.safety.clock import SystemWallClock
    from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
    from feedhelm_mcp.scheduling.model import NewSchedule
    from feedhelm_mcp.scheduling.store import ScheduleStore

    ScheduleStore(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock()).insert(
        NewSchedule(
            replay_tool="publish_image",
            kind="image",
            args={"a": 1},
            payload_hash="h",
            request_key="r",
            scheduled_at=SystemWallClock().now().timestamp() + 3600,
            display_tz="UTC",
            ig_user_id="1",
        )
    )
    args = cli_main.build_parser().parse_args(["runner", "uninstall", "--lang", "en"])
    from feedhelm_mcp.redact.redactor import Redactor

    code = cli_runner.cmd_runner_uninstall(args, Redactor(), is_tty=lambda: True, ask=lambda _q: "n")
    assert code == 0 and not paused_flag_path(state_dir()).exists()

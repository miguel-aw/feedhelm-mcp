"""The shared circuit breaker: Meta block-style answers stop every writer until the person resumes."""

from pathlib import Path
from typing import Any

import pytest
import respx

from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.block_signal import block_reason
from feedhelm_mcp.graph.errors import GraphError, error_from_response
from feedhelm_mcp.i18n.catalog import MESSAGES, t
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.audit import AuditLog
from feedhelm_mcp.safety.clock import SystemWallClock
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph, make_reader, make_writer
from feedhelm_mcp.safety.guard import WriteGuard
from feedhelm_mcp.safety.idempotency import IdempotencyStore
from feedhelm_mcp.safety.models import Preview, WriteOutcome, WriteRequest
from feedhelm_mcp.safety.pending import PendingStore
from feedhelm_mcp.safety.problems import SafetyProblem
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling import meta_halt
from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.tools.halt_notice import halt_line
from tests.fakes.clock import FakeWallClock
from tests.fakes.relaxed import RELAXED

HOUR = 3600


def _error(code: int, subcode: int | None = None, message: str = "x", status: int = 400) -> GraphError:
    inner: dict[str, Any] = {"code": code, "message": message, "fbtrace_id": "T1"}
    if subcode is not None:
        inner["error_subcode"] = subcode
    return error_from_response(status, {"error": inner}, {}, Redactor())


@pytest.mark.parametrize(
    ("code", "subcode", "message", "reason"),
    [
        (200, 5258005, "x", "account_locked"),
        (368, None, "x", "policy_block"),
        (4, 2207051, "x", "spam_flagged"),
        (25, 2207050, "x", "account_restricted"),
        (1, None, "Action blocked: you are temporarily blocked", "action_blocked"),
        (1, None, "We restrict certain activity to protect our community", "action_blocked"),
    ],
)
def test_block_style_errors_are_recognised(code: int, subcode: int | None, message: str, reason: str) -> None:
    assert block_reason(_error(code, subcode, message)) == reason


@pytest.mark.parametrize(
    ("code", "subcode"), [(100, None), (4, None), (190, None), (10, None), (2, None), (200, 1545041)]
)
def test_ordinary_error_codes_are_not_blocks(code: int, subcode: int | None) -> None:
    assert block_reason(_error(code, subcode)) is None


def test_a_refusal_made_here_is_not_a_meta_signal() -> None:
    local = _error(200, 5258005)
    local.local = True
    assert block_reason(local) is None
    assert block_reason(ValueError("nope")) is None


class Rig:
    def __init__(self, tmp_path: Path, **limits: Any) -> None:
        self.clock = FakeWallClock()
        self.settings = Settings(write_capabilities=["comments"], **{**RELAXED, **limits})  # type: ignore[list-item]
        self.tmp_path = tmp_path
        self.db = open_db(tmp_path / "state" / "safety.db")
        self.store = ScheduleStore(self.db, self.clock)
        self.executed = 0

    def new_guard(self) -> WriteGuard:
        rd = Redactor()
        return WriteGuard(
            self.settings,
            AuditLog(
                self.tmp_path / "state" / "audit-log.jsonl",
                max_bytes=1_000_000,
                keep_files=5,
                redactor=rd,
                clock=self.clock,
            ),
            PendingStore(self.db, self.clock, 600, redactor=rd),
            IdempotencyStore(self.db, self.clock, 3600),
            self.clock,
            lambda: make_reader(object()),  # type: ignore[arg-type]
            lambda: make_writer(object()),  # type: ignore[arg-type]
            db=self.db,
            halt_store=ScheduleStore(self.db, self.clock),
        )

    async def run(
        self,
        guard: WriteGuard,
        *,
        exc: BaseException | None = None,
        dry_run: bool = False,
        local: bool = False,
        n: int = 0,
    ) -> WriteOutcome:
        async def preview(reader: ReadOnlyGraph) -> Preview:
            return Preview(summary_key="write.dry_run")

        async def execute(writer: GraphWriter) -> str:
            self.executed += 1
            if exc is not None:
                raise exc
            return "9001"

        return await guard.run(
            WriteRequest(
                tool="demo_reply", capability="comments", args={"media_id": "1", "n": n}, local=local
            ),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=None,
            idempotency_key=None,
        )


async def test_a_block_answer_halts_every_later_write_even_in_a_new_guard(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(GraphError):
        await rig.run(rig.new_guard(), exc=_error(368))
    info = meta_halt.active(rig.store)
    assert info is not None and info.reason == "policy_block"
    assert info.hours_left(rig.clock.now().timestamp()) == 24  # the default cooling-off
    with pytest.raises(SafetyProblem) as refused:  # a restart: a brand new guard reads the saved halt
        await rig.run(rig.new_guard(), n=1)
    assert refused.value.key == "write.blocked_meta_halt" and refused.value.fields["hours"] == 24
    assert rig.executed == 1  # nothing was sent after the block


async def test_the_halt_never_clears_by_itself_and_the_message_changes_after_the_cooling_off(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(GraphError):
        await rig.run(rig.new_guard(), exc=_error(200, 5258005))
    rig.clock.advance(25 * HOUR)
    with pytest.raises(SafetyProblem) as refused:
        await rig.run(rig.new_guard(), n=1)
    assert refused.value.key == "write.blocked_meta_halt_over"
    assert rig.executed == 1
    meta_halt.clear(rig.store)
    assert (await rig.run(rig.new_guard(), n=2)).status == "done"


async def test_the_cooling_off_is_configurable_and_capped_at_a_week(tmp_path: Path) -> None:
    rig = Rig(tmp_path, meta_block_cooldown_hours=48)
    with pytest.raises(GraphError):
        await rig.run(rig.new_guard(), exc=_error(368))
    info = meta_halt.active(rig.store)
    assert info is not None and info.hours_left(rig.clock.now().timestamp()) == 48
    with pytest.raises(ValueError, match="meta_block_cooldown_hours"):
        Settings(meta_block_cooldown_hours=169)
    assert Settings().meta_block_cooldown_hours == 24


async def test_reads_dry_runs_and_local_changes_stay_allowed_while_halted(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    meta_halt.trip(rig.store, "policy_block", rig.clock.now().timestamp())
    assert (await rig.run(rig.new_guard(), dry_run=True)).status == "dry_run"
    assert (await rig.run(rig.new_guard(), local=True)).status == "done"
    with pytest.raises(SafetyProblem):
        await rig.run(rig.new_guard())


async def test_ordinary_failures_do_not_halt(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(GraphError):
        await rig.run(rig.new_guard(), exc=_error(100, None, "bad id"))
    assert meta_halt.active(rig.store) is None
    assert (await rig.run(rig.new_guard(), n=1)).status == "done"


async def test_three_token_rejections_in_an_hour_halt_but_two_do_not(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for n in range(2):
        with pytest.raises(GraphError):
            await rig.run(rig.new_guard(), exc=_error(190, None, "bad token", 401), n=n)
        rig.clock.advance(60)
    assert meta_halt.active(rig.store) is None
    with pytest.raises(GraphError):
        await rig.run(rig.new_guard(), exc=_error(190, None, "bad token", 401), n=3)
    info = meta_halt.active(rig.store)
    assert info is not None and info.reason == "repeated_auth_failures"


async def test_old_token_rejections_do_not_add_up(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for n in range(3):
        with pytest.raises(GraphError):
            await rig.run(rig.new_guard(), exc=_error(190, None, "bad token", 401), n=n)
        rig.clock.advance(2 * HOUR)
    assert meta_halt.active(rig.store) is None


def test_a_longer_halt_is_never_shortened_and_keeps_its_first_reason(tmp_path: Path) -> None:
    clock = FakeWallClock()
    store = ScheduleStore(open_db(tmp_path / "s.db"), clock)
    now = clock.now().timestamp()
    meta_halt.trip(store, "spam_flagged", now, 72)
    meta_halt.trip(store, "policy_block", now, 24)
    info = meta_halt.active(store)
    assert info is not None and info.reason == "spam_flagged" and info.hours_left(now) == 72


def test_the_runner_account_lock_uses_the_same_halt(tmp_path: Path) -> None:
    from feedhelm_mcp.runner import blocks

    clock = FakeWallClock()
    store = ScheduleStore(open_db(tmp_path / "s.db"), clock)
    blocks.halt(store)
    info = meta_halt.active(store)
    assert blocks.halted(store) and info is not None and info.reason == "account_locked"
    assert info.hours_left(clock.now().timestamp()) == 24


def test_halt_texts_exist_in_both_languages_and_say_reading_still_works() -> None:
    for key in ("write.blocked_meta_halt", "write.blocked_meta_halt_over", "halt.status_cooling"):
        assert MESSAGES[key]["en"] != MESSAGES[key]["pt-BR"]
    assert "Reading still works" in t("write.blocked_meta_halt", "en", hours=3)
    assert "Ler continua funcionando" in t("write.blocked_meta_halt", "pt-BR", hours=3)
    info = meta_halt.HaltInfo("policy_block", 1_000_000.0)
    assert "3 hour" in (halt_line(info, 1_000_000.0 - 3 * HOUR, "en") or "")
    assert "feedhelm resume" in (halt_line(info, 2_000_000.0, "en") or "")
    assert halt_line(None, 0.0, "en") is None


# ---- the person-run command and the diagnostics ----


def _store() -> ScheduleStore:
    return ScheduleStore(open_db(state_dir() / SAFETY_DB_NAME), SystemWallClock())


def test_resume_refuses_during_the_cooling_off_then_clears_with_early(
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = _store()
    meta_halt.trip(store, "policy_block", store.now(), 24)
    assert cli_main.main(["resume", "--yes", "--lang", "en"]) == 1
    assert "feedhelm resume --early" in capsys.readouterr().err
    assert meta_halt.active(store) is not None
    assert cli_main.main(["resume", "--yes", "--early", "--lang", "en"]) == 0
    assert t("halt.resume_done", "en") in capsys.readouterr().out
    assert meta_halt.active(store) is None and store.runner_get(RunnerKey.HALT_UNTIL) is None


def test_resume_after_the_cooling_off_needs_no_early_flag(capsys: pytest.CaptureFixture[str]) -> None:
    store = _store()
    meta_halt.trip(store, "policy_block", store.now() - 25 * HOUR, 24)
    assert cli_main.main(["resume", "--yes", "--lang", "en"]) == 0
    assert meta_halt.active(store) is None


def test_resume_without_a_terminal_and_without_yes_changes_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = _store()
    meta_halt.trip(store, "policy_block", store.now() - 25 * HOUR, 24)
    assert cli_main.main(["resume", "--lang", "en"]) == 1  # pytest has no terminal
    assert meta_halt.active(store) is not None


def test_runner_tick_while_halted_makes_no_request(
    capsys: pytest.CaptureFixture[str], fake_graph: respx.MockRouter
) -> None:
    store = _store()
    meta_halt.trip(store, "policy_block", store.now(), 24)
    assert cli_main.main(["runner", "tick"]) == 0
    assert not fake_graph.calls


def test_doctor_and_verify_show_the_pause(
    capsys: pytest.CaptureFixture[str], fake_graph: respx.MockRouter
) -> None:
    from feedhelm_mcp.services.doctor import check_meta_halt
    from tests.fakes.clock import FakeWallClock as Clock

    now = Clock().now()
    ok = check_meta_halt(None, now)
    assert ok.status.value == "pass" and ok.message_key == "doctor.meta_halt.pass"
    halted = check_meta_halt(meta_halt.HaltInfo("policy_block", now.timestamp() + 5 * HOUR), now)
    assert halted.status.value == "fail" and halted.fields["hours"] == 5
    assert halted.fix_key == "doctor.fix.meta_halt"
    store = _store()
    meta_halt.trip(store, "policy_block", store.now(), 24)
    assert cli_main.main(["verify", "--lang", "en"]) in (0, 1)
    assert "Changes are stopped on purpose" in capsys.readouterr().out

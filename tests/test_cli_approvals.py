"""`approvals` and `approve`: full payload shown, TTY plus typed yes, token printed once."""

import argparse
import json
import re

import pytest

from feedhelm_mcp.cli import approvals as cli_approvals
from feedhelm_mcp.cli import main as cli_main
from feedhelm_mcp.config.paths import state_dir
from feedhelm_mcp.i18n.catalog import KEY_PATTERN
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.safety.payload import canonical_hash
from feedhelm_mcp.safety.pending import MAX_PAYLOAD_BYTES, PendingApproval, PendingStore
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.safety.tokens_verify import consume
from tests.fakes.clock import FakeWallClock

TTL = 600
LONG = "long text segment " * 60  # 1080 chars


def _db() -> object:
    return open_db(state_dir() / SAFETY_DB_NAME)


def _seed(
    clock: FakeWallClock,
    tool: str = "demo_tool",
    payload: dict | None = None,
    redactor: Redactor | None = None,
) -> PendingApproval:
    store = PendingStore(_db(), clock, TTL, redactor=redactor or Redactor())  # type: ignore[arg-type]
    args = payload if payload is not None else {"text": LONG, "n": 3}
    return store.record(tool, canonical_hash(tool, args), args)


def _args(*argv: str) -> argparse.Namespace:
    return cli_main.build_parser().parse_args(list(argv))


def _no_key_lines(text: str) -> None:
    for line in text.splitlines():
        assert not KEY_PATTERN.match(line.strip())


def _list(clock: FakeWallClock, *argv: str) -> int:
    return cli_approvals.cmd_approvals(_args("approvals", *argv), Redactor(), clock=clock)


def _approve(
    clock: FakeWallClock,
    pending_id: str,
    *,
    tty: bool = True,
    answer: str = "yes",
    asked: list[str] | None = None,
    lang: str = "en",
    redactor: Redactor | None = None,
) -> int:
    def ask(prompt: str) -> str:
        if asked is not None:
            asked.append(prompt)
        return answer

    return cli_approvals.cmd_approve(
        _args("approve", pending_id, "--lang", lang),
        redactor or Redactor(),
        clock=clock,
        is_tty=lambda: tty,
        ask=ask,
    )


def _token_lines(text: str) -> list[str]:
    """The token is printed alone on one line: 22+ url-safe characters and nothing else."""
    return [ln.strip() for ln in text.splitlines() if re.fullmatch(r"[A-Za-z0-9_-]{22,}", ln.strip())]


def _token_from(out: str) -> str:
    lines = _token_lines(out)
    assert len(lines) == 1, out
    return lines[0]


# ---- approvals (list) ----------------------------------------------------------------


def test_list_empty_is_plain_and_exit_zero(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    assert _list(clock, "--lang", "en") == 0
    en = capsys.readouterr().out
    assert _list(clock, "--lang", "pt-BR") == 0
    pt = capsys.readouterr().out
    assert en.strip() and pt.strip() and en != pt
    _no_key_lines(en + pt)


def test_list_shows_id_tool_expiry_and_full_payload(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    row = _seed(clock)
    assert _list(clock, "--lang", "en") == 0
    out = capsys.readouterr().out
    assert row.id in out and "demo_tool" in out and LONG in out and "3" in out
    assert row.expires_at.strftime("%H:%M") in out
    _no_key_lines(out)


def test_list_language_changes_headings(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    _seed(clock)
    _list(clock, "--lang", "en")
    en = capsys.readouterr().out
    _list(clock, "--lang", "pt-BR")
    pt = capsys.readouterr().out
    assert en.splitlines()[0] != pt.splitlines()[0]


def test_list_skips_expired_and_supports_json(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    row = _seed(clock)
    assert _list(clock, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert [d["id"] for d in data] == [row.id] and data[0]["payload"]["text"] == LONG
    clock.advance(TTL + 1)
    assert _list(clock, "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_list_canary_absent(capsys: pytest.CaptureFixture[str], canary: str) -> None:
    clock = FakeWallClock()
    secret = canary + "-secretvalue"
    redactor = Redactor()
    redactor.register(secret)
    _seed(clock, payload={"text": f"hello {secret}"}, redactor=redactor)
    cli_approvals.cmd_approvals(_args("approvals"), redactor, clock=clock)
    cli_approvals.cmd_approvals(_args("approvals", "--json"), redactor, clock=clock)
    out, err = capsys.readouterr()
    assert secret not in out and secret not in err


def test_main_routes_approvals(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.main(["approvals", "--lang", "en"]) == 0
    assert capsys.readouterr().out.strip()


# ---- approve ----------------------------------------------------------------------------


def test_non_interactive_refuses_and_issues_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    row = _seed(clock)
    asked: list[str] = []
    assert _approve(clock, row.id, tty=False, asked=asked) != 0
    out, err = capsys.readouterr()
    assert asked == [] and _token_lines(out + err) == [] and (out + err).strip()
    store = PendingStore(_db(), clock, TTL)  # type: ignore[arg-type]
    assert [r.id for r in store.list_open()] == [row.id]
    _no_key_lines(out + err)


@pytest.mark.parametrize("answer", ["yes", "  YES ", "sim", "Sim"])
def test_typed_yes_or_sim_issues_a_verifying_token(capsys: pytest.CaptureFixture[str], answer: str) -> None:
    clock = FakeWallClock()
    row = _seed(clock)
    assert _approve(clock, row.id, answer=answer) == 0
    out = capsys.readouterr().out
    token = _token_from(out)
    assert LONG in out and "demo_tool" in out
    db = _db()
    h = canonical_hash("demo_tool", {"text": LONG, "n": 3})
    assert consume(db, clock, token, "demo_tool", h) == "accepted"  # type: ignore[arg-type]


def test_token_rejected_for_other_hash(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    row = _seed(clock)
    assert _approve(clock, row.id) == 0
    token = _token_from(capsys.readouterr().out)
    other = canonical_hash("demo_tool", {"text": "different"})
    assert consume(_db(), clock, token, "demo_tool", other) == "changed"  # type: ignore[arg-type]


@pytest.mark.parametrize("answer", ["", "y", "no", "yes please", "yess"])
def test_anything_else_aborts(capsys: pytest.CaptureFixture[str], answer: str) -> None:
    clock = FakeWallClock()
    row = _seed(clock)
    assert _approve(clock, row.id, answer=answer) != 0
    out, err = capsys.readouterr()
    assert _token_lines(out + err) == []
    assert [r.id for r in PendingStore(_db(), clock, TTL).list_open()] == [row.id]  # type: ignore[arg-type]


def test_truncated_row_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    row = _seed(clock, payload={"text": "x" * (MAX_PAYLOAD_BYTES + 5)})
    assert row.truncated
    asked: list[str] = []
    assert _approve(clock, row.id, asked=asked) != 0
    out, err = capsys.readouterr()
    assert asked == [] and _token_lines(out + err) == []
    _no_key_lines(out + err)


def test_unknown_expired_and_already_approved(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    assert _approve(clock, "deadbeef") != 0
    unknown = capsys.readouterr()
    row = _seed(clock)
    assert _approve(clock, row.id) == 0
    capsys.readouterr()
    assert _approve(clock, row.id) != 0
    again = capsys.readouterr()
    stale = _seed(clock, payload={"text": "later"})
    clock.advance(TTL + 1)
    assert _approve(clock, stale.id) != 0
    expired = capsys.readouterr()
    messages = {unknown.err + unknown.out, again.err + again.out, expired.err + expired.out}
    assert len(messages) == 3
    for m in messages:
        assert _token_lines(m) == [] and m.strip()
        _no_key_lines(m)


def test_language_differs(capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeWallClock()
    _approve(clock, "deadbeef", lang="en")
    en = capsys.readouterr().err
    _approve(clock, "deadbeef", lang="pt-BR")
    pt = capsys.readouterr().err
    assert en != pt


def test_access_token_canary_never_shown_and_token_once(
    capsys: pytest.CaptureFixture[str], canary: str, caplog: pytest.LogCaptureFixture
) -> None:
    clock = FakeWallClock()
    secret = canary + "-secretvalue"
    redactor = Redactor()
    redactor.register(secret)
    row = _seed(clock, payload={"text": f"note {secret}"}, redactor=redactor)
    assert _approve(clock, row.id, redactor=redactor) == 0
    out, err = capsys.readouterr()
    token = _token_from(out)
    assert secret not in out + err and secret not in caplog.text
    assert (out + err).count(token) == 1 and token not in caplog.text


def test_main_routes_approve_without_event_loop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    def boom(*a: object, **k: object) -> None:
        raise AssertionError("approve must run without an event loop")

    monkeypatch.setattr(asyncio, "run", boom)
    assert cli_main.main(["approve", "deadbeef"]) != 0  # stdin is not a terminal under pytest
    assert capsys.readouterr().err.strip()

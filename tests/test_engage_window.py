"""Messaging window table and verdict: fails closed on every unclear case."""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from feedhelm_mcp.engage.window import STANDARD_WINDOW_HOURS, WINDOW_RULES, DmFact, window_verdict

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def _in(age: timedelta) -> DmFact:
    return DmFact(created_time=NOW - age, from_me=False)


def _out(age: timedelta) -> DmFact:
    return DmFact(created_time=NOW - age, from_me=True)


def test_rules_table() -> None:
    assert {k: (r.hours, r.offered) for k, r in WINDOW_RULES.items()} == {
        "standard": (24, True),
        "human_agent": (168, False),
        "click_to_direct_ad": (168, False),
        "private_reply": (168, False),
    }
    assert [r.note_key for r in WINDOW_RULES.values()] == [
        "limits.dm_window_standard",
        "limits.dm_human_agent",
        "limits.dm_ctd_ad",
        "limits.private_reply",
    ]
    assert STANDARD_WINDOW_HOURS == 24 == WINDOW_RULES["standard"].hours


def test_open_at_23h50() -> None:
    fact = _in(timedelta(hours=23, minutes=50))
    verdict = window_verdict([fact], now=NOW, margin_s=300)
    assert verdict.state == "open"
    assert verdict.closes_at == fact.created_time + timedelta(hours=24)


def test_closed_inside_margin_and_after() -> None:
    assert window_verdict([_in(timedelta(hours=23, minutes=56))], now=NOW, margin_s=300).state == "closed"
    assert window_verdict([_in(timedelta(hours=24, minutes=1))], now=NOW, margin_s=300).state == "closed"


def test_zero_margin_opens_until_24h() -> None:
    assert window_verdict([_in(timedelta(hours=23, minutes=59))], now=NOW, margin_s=0).state == "open"


def test_newest_inbound_is_the_anchor_and_outbound_never_opens() -> None:
    facts = [_in(timedelta(hours=30)), _in(timedelta(hours=2)), _out(timedelta(minutes=1))]
    assert window_verdict(facts, now=NOW, margin_s=300).state == "open"
    assert (
        window_verdict([_in(timedelta(hours=30)), _out(timedelta(minutes=1))], now=NOW, margin_s=300).state
        == "closed"
    )
    assert window_verdict([_out(timedelta(minutes=1))], now=NOW, margin_s=300).state == "closed"


def test_empty_is_closed() -> None:
    assert window_verdict([], now=NOW, margin_s=300).state == "closed"


def test_unknown_sender_newer_than_newest_inbound_is_unknown() -> None:
    unknown = DmFact(created_time=NOW - timedelta(minutes=1), from_me=None)
    assert window_verdict([_in(timedelta(hours=2)), unknown], now=NOW, margin_s=300).state == "unknown"


def test_unknown_sender_older_than_newest_inbound_is_ignored() -> None:
    unknown = DmFact(created_time=NOW - timedelta(hours=5), from_me=None)
    assert window_verdict([unknown, _in(timedelta(hours=2))], now=NOW, margin_s=300).state == "open"


def test_inbound_without_time_is_unknown() -> None:
    assert (
        window_verdict([DmFact(created_time=None, from_me=False)], now=NOW, margin_s=300).state == "unknown"
    )


def test_future_inbound_is_unknown() -> None:
    future = DmFact(created_time=NOW + timedelta(minutes=10), from_me=False)
    assert window_verdict([future], now=NOW, margin_s=300).state == "unknown"


def test_naive_datetimes_and_negative_margin_raise() -> None:
    naive = datetime(2026, 11, 20, 12, 0)
    with pytest.raises(ValueError):
        window_verdict([], now=naive, margin_s=300)
    with pytest.raises(ValueError):
        window_verdict([DmFact(created_time=naive, from_me=False)], now=NOW, margin_s=300)
    with pytest.raises(ValueError):
        window_verdict([], now=NOW, margin_s=-1)


def test_engage_package_is_pure() -> None:
    forbidden = ("httpx", "sqlite3", "anyio", "os", "feedhelm_mcp.i18n", "feedhelm_mcp.tools")
    pkg = Path(__file__).resolve().parents[1] / "src" / "feedhelm_mcp" / "engage"
    for path in pkg.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not any(name == f or name.startswith(f + ".") for f in forbidden), (path, name)

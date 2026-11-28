"""Plain-language digest counts for the last 24 hours (AUTO-08)."""

from pathlib import Path

from feedhelm_mcp.autoreply.digest import DigestCounts, build
from feedhelm_mcp.autoreply.model import InboxState
from feedhelm_mcp.i18n.catalog import MESSAGES, t
from tests.test_autoreply_store import DAY, T0, Clock, add, make


def test_build_yields_the_key_and_numbers_only() -> None:
    key, fields = build(DigestCounts(new=5, answered=3, waiting=1, skipped=1))
    assert key == "autoreply.digest"
    assert fields == {"new": 5, "answered": 3, "waiting": 1, "skipped": 1}
    assert key in MESSAGES
    assert t(key, "en", **fields) == "5 new comments, 3 answered by rules, 1 waiting for you, 1 skipped."


def test_counts_cover_the_last_24_hours(tmp_path: Path) -> None:
    store, clock = make(tmp_path, Clock())
    add(store, "1", state=InboxState.WAITING, clock=clock)
    add(store, "2", state=InboxState.SKIPPED, clock=clock)
    add(store, "3", clock=clock)
    store.claim_for_send("3", "h")
    store.finish_replied("3", "r")
    clock.t += 2 * DAY
    add(store, "4", state=InboxState.WAITING, clock=clock)
    counts = store.counts(since=clock.t - DAY)
    assert counts == DigestCounts(new=1, answered=0, waiting=2, skipped=0)
    older = store.counts(since=T0 - 1)
    assert older == DigestCounts(new=4, answered=1, waiting=2, skipped=1)

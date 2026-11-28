"""The comment inbox: dedupe, guarded transitions, intents, retention (AUTO-01, AUTO-05)."""

import os
import stat
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.model import InboxState
from feedhelm_mcp.autoreply.paths import autoreply_dir, consent_exists, db_path
from feedhelm_mcp.autoreply.store import AutoreplyStore, IngestResult, StoreLimits
from feedhelm_mcp.config.settings import Settings

DAY = 86400.0
T0 = 1_800_000_000.0


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


def limits(**kw: int) -> StoreLimits:
    base = StoreLimits.from_settings(Settings())
    values = {**base.__dict__, **kw}
    return StoreLimits(**values)


def make(tmp_path: Path, clock: Clock | None = None, **kw: int) -> tuple[AutoreplyStore, Clock]:
    clock = clock or Clock()
    return AutoreplyStore.open(tmp_path / "ar", clock, limits(**kw)), clock


def add(
    store: AutoreplyStore,
    cid: str,
    *,
    state: InboxState = InboxState.MATCHED,
    at: float | None = None,
    user: str | None = "ann",
    text: str | None = "thanks a lot",
    clock: Clock | None = None,
) -> IngestResult:
    ts = at if at is not None else (clock.t - 60 if clock else T0 - 60)
    return store.ingest(
        comment_id=cid,
        media_id="555",
        ig_user_id="999",
        username_key=user,
        text=text,
        commented_at=ts,
        state=state,
    )


def test_nothing_is_created_by_the_paths_helpers(tmp_path: Path) -> None:
    state = tmp_path / "ar"
    assert consent_exists(state) is False
    assert not state.exists()


def test_schema_is_idempotent_and_files_are_private(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    store.ensure_schema()
    again = AutoreplyStore.open(tmp_path / "ar", clock, limits())
    again.ensure_schema()
    folder = autoreply_dir(tmp_path / "ar")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(db_path(tmp_path / "ar").stat().st_mode) == 0o600
    assert consent_exists(tmp_path / "ar") is True


def test_ingest_dedupes_across_two_connections(tmp_path: Path) -> None:
    first, clock = make(tmp_path)
    second, _ = make(tmp_path, clock)
    assert add(first, "100", clock=clock) is IngestResult.NEW
    assert add(second, "100", clock=clock) is IngestResult.DUPLICATE
    assert first.count_rows() == 1


@pytest.mark.parametrize("bad", ["", "abc", "1; DROP TABLE comment_inbox", "12 34", "1" * 40])
def test_comment_ids_must_be_digits(tmp_path: Path, bad: str) -> None:
    store, clock = make(tmp_path)
    with pytest.raises(ValueError, match="comment id"):
        add(store, bad, clock=clock)


def test_text_is_capped_and_hashed_and_username_kept_only_as_key(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", text="x" * 900, clock=clock)
    row = store.get("1")
    assert row is not None
    assert row.text is not None and len(row.text) == 500
    assert row.text_len == 900
    assert row.text_sha is not None and len(row.text_sha) == 16
    assert row.username_key == "ann"


def test_claim_for_send_is_exclusive_and_records_intent(tmp_path: Path) -> None:
    first, clock = make(tmp_path)
    second, _ = make(tmp_path, clock)
    add(first, "1", clock=clock)
    assert first.claim_for_send("1", "h" * 64) is True
    assert second.claim_for_send("1", "h" * 64) is False
    row = first.get("1")
    assert row is not None
    assert (row.state, row.attempts, row.intent_at, row.reply_hash) == (
        InboxState.SENDING,
        1,
        clock.t,
        "h" * 64,
    )


@pytest.mark.parametrize(
    "state",
    [InboxState.WAITING, InboxState.SKIPPED, InboxState.REPLIED, InboxState.UNKNOWN, InboxState.FAILED],
)
def test_claim_only_from_matched(tmp_path: Path, state: InboxState) -> None:
    store, clock = make(tmp_path)
    add(store, "1", state=state, clock=clock)
    assert store.claim_for_send("1", "h") is False


def test_finish_and_refund_transitions_are_guarded(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", clock=clock)
    assert store.finish_replied("1", "r1") is False  # not sending yet
    assert store.refund_to_matched("1") is False
    store.claim_for_send("1", "h")
    assert store.refund_to_matched("1") is True
    row = store.get("1")
    assert row is not None and row.state is InboxState.MATCHED and row.intent_at is None
    assert row.attempts == 0
    store.claim_for_send("1", "h")
    assert store.finish_replied("1", "r1") is True
    row = store.get("1")
    assert row is not None and row.state is InboxState.REPLIED and row.reply_id == "r1"
    assert store.refund_to_matched("1") is False
    assert store.finish_failed("1", "x") is False


def test_unknown_and_failed_never_return_to_matched(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    for cid, finish in (("1", store.mark_unknown), ("2", lambda c: store.finish_failed(c, "graph_error"))):
        add(store, cid, clock=clock)
        store.claim_for_send(cid, "h")
        assert finish(cid) is True
        assert store.refund_to_matched(cid) is False
        assert store.claim_for_send(cid, "h") is False
        assert store.set_matched(cid, "rule", "h") is False
    assert store.mark_handled("1") is True  # the person may close it


def test_set_matched_mark_skipped_mark_handled(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", state=InboxState.WAITING, clock=clock)
    assert store.set_matched("1", "thanks", "h" * 64) is True
    row = store.get("1")
    assert row is not None and row.state is InboxState.MATCHED and row.rule_id == "thanks"
    assert store.mark_skipped("1", "too_old") is True
    row = store.get("1")
    assert row is not None and (row.state, row.reason) == (InboxState.SKIPPED, "too_old")
    assert store.mark_skipped("1", "own") is False
    add(store, "2", state=InboxState.WAITING, clock=clock)
    assert store.mark_handled("2") is True
    assert store.mark_handled("2") is False


def test_sending_and_replied_rows_cannot_be_handled_or_skipped(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", clock=clock)
    store.claim_for_send("1", "h")
    assert store.mark_handled("1") is False
    assert store.mark_skipped("1", "own") is False


def test_intents_count_sending_unknown_and_replied_rows(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    for cid in ("1", "2", "3"):
        add(store, cid, user=f"u{cid}", clock=clock)
        store.claim_for_send(cid, "h")
        clock.t += 600
    store.mark_unknown("2")
    store.finish_replied("3", "r")
    add(store, "4", clock=clock)
    found = store.intents(since=T0)
    assert [i.at for i in found] == [T0, T0 + 600, T0 + 1200]
    assert [i.username_key for i in found] == ["u1", "u2", "u3"]
    assert len(store.intents(since=T0 + 600)) == 2
    assert all(i.tier == "rules" for i in found)


def test_rows_in_states(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", state=InboxState.WAITING, clock=clock)
    add(store, "2", clock=clock)
    assert [r.comment_id for r in store.rows_in_states([InboxState.MATCHED])] == ["2"]
    assert {r.comment_id for r in store.rows_in_states([InboxState.MATCHED, InboxState.WAITING])} == {
        "1",
        "2",
    }


def test_prune_purges_text_after_retention_but_keeps_the_row(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", state=InboxState.REPLIED, text="hello there", clock=clock)
    clock.t += 15 * DAY
    store.prune()
    row = store.get("1")
    assert row is not None and row.text is None and row.draft_text is None
    assert row.text_sha is not None and row.state is InboxState.REPLIED


def test_prune_deletes_finished_rows_after_row_keep_days_only(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", state=InboxState.REPLIED, clock=clock)
    add(store, "2", state=InboxState.SKIPPED, clock=clock)
    clock.t += 29 * DAY
    store.prune()
    assert store.count_rows() == 2
    clock.t += 3 * DAY
    store.prune()
    assert store.count_rows() == 0


def test_prune_never_deletes_open_rows_or_rows_inside_the_age_window(tmp_path: Path) -> None:
    # Limits built directly (bypassing the settings validator) to prove the store guards itself.
    store, clock = make(tmp_path, max_age_seconds=48 * 3600, row_keep_days=1, retention_days=1)
    add(store, "1", state=InboxState.WAITING, at=T0 - 5 * DAY, clock=clock)
    add(store, "2", state=InboxState.REPLIED, at=T0 - 30 * 3600, clock=clock)
    store.prune()
    assert store.get("1") is not None
    assert store.get("2") is not None  # past the keep days, still inside the age window
    clock.t += 20 * 3600
    store.prune()
    assert store.get("2") is None
    assert store.get("1") is not None  # open rows stay until they are marked too_old


def test_inbox_full_stops_ingest_without_deleting(tmp_path: Path) -> None:
    store, clock = make(tmp_path, max_rows=100)
    for i in range(100):
        assert add(store, str(1000 + i), clock=clock) is IngestResult.NEW
    assert add(store, "5000", clock=clock) is IngestResult.FULL
    assert store.count_rows() == 100
    assert store.kv_get("inbox_full_at") is not None
    assert add(store, "1000", clock=clock) is IngestResult.DUPLICATE
    store.prune()
    assert store.count_rows() == 100


def test_kv_and_media_cursor(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    assert store.kv_get("enabled_at") is None
    store.kv_set("enabled_at", "123")
    assert store.kv_get("enabled_at") == "123"
    store.kv_set("enabled_at", "456")
    assert store.kv_get("enabled_at") == "456"
    store.kv_delete("enabled_at")
    assert store.kv_get("enabled_at") is None
    assert store.media_get("m1") is None
    store.media_set("m1", 4)
    store.media_set("m1", 5)
    assert store.media_get("m1") == (5, clock.t)


def test_sql_injection_in_text_is_stored_as_data(tmp_path: Path) -> None:
    store, clock = make(tmp_path)
    add(store, "1", text="'); DROP TABLE comment_inbox;--", clock=clock)
    assert store.count_rows() == 1
    row = store.get("1")
    assert row is not None and row.text == "'); DROP TABLE comment_inbox;--"


def test_the_database_lives_only_under_the_autoreply_folder(tmp_path: Path) -> None:
    make(tmp_path)
    found = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path).rglob("*") if p.is_file())
    assert found and all(name.startswith("ar/autoreply/") for name in found)
    assert not os.path.exists(tmp_path / "ar" / "safety.db")

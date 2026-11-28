"""Pure pacing: which single comment may be answered now, or how long to wait (AUTO-04, AUTO-05)."""

import zlib
from itertools import pairwise

from feedhelm_mcp.autoreply.model import AutoreplyPolicy, InboxRow, InboxState, Intent, WaitReason
from feedhelm_mcp.autoreply.policy import Pick, Wait, expired_rows, pick_next
from feedhelm_mcp.config.settings import Settings

NOW = 1_800_000_000.0
RULES = AutoreplyPolicy.from_settings(Settings())
AI = AutoreplyPolicy.from_settings(Settings(), "ai")


def row(
    cid: str, age: float = 600, user: str | None = None, state: InboxState = InboxState.MATCHED
) -> InboxRow:
    return InboxRow(
        comment_id=cid,
        media_id="1",
        ig_user_id="9",
        username_key=user if user is not None else f"user{cid}",
        text="x",
        text_len=1,
        text_sha=None,
        commented_at=NOW - age,
        first_seen_at=NOW - age,
        updated_at=NOW - age,
        state=state,
    )


def intent(ago: float, user: str | None = "other") -> Intent:
    return Intent(at=NOW - ago, tier="rules", username_key=user)


def jitter(cid: str, base: int) -> float:
    return base * (1 + (zlib.crc32(cid.encode()) % 30) / 100)


def test_policy_comes_from_settings() -> None:
    assert (RULES.cap_hour, RULES.cap_day, RULES.min_interval_seconds) == (3, 15, 600)
    assert (AI.cap_hour, AI.cap_day, AI.min_interval_seconds, AI.tier) == (1, 5, 1800, "ai")


def test_nothing_due() -> None:
    assert pick_next([], [], NOW, RULES) == Wait(WaitReason.NOTHING_DUE, 0)


def test_picks_the_oldest_eligible_first() -> None:
    result = pick_next([row("2", age=100), row("1", age=900), row("3", age=500)], [], NOW, RULES)
    assert isinstance(result, Pick) and result.row.comment_id == "1"


def test_only_matched_rows_are_considered() -> None:
    rows = [row("1", state=InboxState.WAITING), row("2", state=InboxState.SENDING)]
    assert pick_next(rows, [], NOW, RULES) == Wait(WaitReason.NOTHING_DUE, 0)


def test_recent_intent_inside_the_interval_waits_with_jitter() -> None:
    result = pick_next([row("1")], [intent(100)], NOW, RULES)
    assert isinstance(result, Wait) and result.reason is WaitReason.INTERVAL
    expected = int(-(-(jitter("1", 600) - 100) // 1))
    assert result.seconds == expected
    assert 500 <= result.seconds <= 600 * 1.3


def test_jitter_is_deterministic_per_comment_id() -> None:
    a = pick_next([row("42")], [intent(10)], NOW, RULES)
    b = pick_next([row("42")], [intent(10)], NOW, RULES)
    assert a == b


def test_hour_cap() -> None:
    intents = [intent(3500), intent(2500), intent(1500)]
    result = pick_next([row("1")], intents, NOW, RULES)
    assert isinstance(result, Wait) and result.reason is WaitReason.CAP_HOUR
    assert result.seconds == 100


def test_day_cap() -> None:
    intents = [intent(4000 + i * 4000) for i in range(15)]
    assert all(i.at > NOW - 86400 for i in intents)
    result = pick_next([row("1")], intents, NOW, RULES)
    assert isinstance(result, Wait) and result.reason is WaitReason.CAP_DAY
    assert result.seconds > 0


def test_ai_tier_is_tighter() -> None:
    intents = [intent(2000)]
    assert isinstance(pick_next([row("1")], intents, NOW, RULES), Pick)
    waited = pick_next([row("1")], intents, NOW, AI)
    assert isinstance(waited, Wait) and waited.reason in (WaitReason.INTERVAL, WaitReason.CAP_HOUR)
    five = [intent(5000 + i * 5000) for i in range(5)]
    day = pick_next([row("1")], five, NOW, AI)
    assert isinstance(day, Wait) and day.reason is WaitReason.CAP_DAY


def test_rows_older_than_the_age_window_are_never_picked() -> None:
    old = row("1", age=RULES.max_age_seconds + 1)
    assert pick_next([old], [], NOW, RULES) == Wait(WaitReason.NOTHING_DUE, 0)
    fresh = row("2", age=RULES.max_age_seconds - 10)
    assert isinstance(pick_next([old, fresh], [], NOW, RULES), Pick)


def test_expired_rows_lists_only_waiting_or_matched_beyond_the_window() -> None:
    rows = [
        row("1", age=RULES.max_age_seconds + 5),
        row("2", age=10),
        row("3", age=RULES.max_age_seconds + 5, state=InboxState.WAITING),
        row("4", age=RULES.max_age_seconds + 5, state=InboxState.REPLIED),
    ]
    assert expired_rows(rows, NOW, RULES) == ["1", "3"]


def test_per_user_limit_passes_over_to_the_next_user() -> None:
    rows = [row("1", age=900, user="ann"), row("2", age=500, user="bob")]
    result = pick_next(rows, [intent(40000, user="ann")], NOW, RULES)
    assert isinstance(result, Pick) and result.row.comment_id == "2"


def test_per_user_limit_with_only_that_user_left_means_nothing_due() -> None:
    rows = [row("1", user="ann")]
    assert pick_next(rows, [intent(40000, user="ann")], NOW, RULES) == Wait(WaitReason.NOTHING_DUE, 0)


def test_per_user_counts_only_the_last_day() -> None:
    rows = [row("1", user="ann")]
    assert isinstance(pick_next(rows, [intent(90000, user="ann")], NOW, RULES), Pick)


def test_never_returns_two_rows() -> None:
    result = pick_next([row(str(i)) for i in range(10)], [], NOW, RULES)
    assert isinstance(result, Pick)


def test_backlog_after_a_long_sleep_drains_slowly_within_caps() -> None:
    # 60 comments, the oldest 8 h old, the Mac asleep for 9 h: no intents yet.
    rows = {str(i): row(str(i), age=8 * 3600 - i * 400) for i in range(60)}
    intents: list[Intent] = []
    sent: list[float] = []
    ages: list[float] = []
    now = NOW
    end = NOW + 36 * 3600
    while now < end:
        result = pick_next([r for r in rows.values()], intents, now, RULES)
        if isinstance(result, Pick):
            sent.append(now)
            ages.append(now - result.row.commented_at)
            intents.append(Intent(at=now, tier="rules", username_key=result.row.username_key))
            del rows[result.row.comment_id]
            now += 1
        else:
            if result.reason is WaitReason.NOTHING_DUE:
                break
            assert result.seconds >= 1
            now += result.seconds
    assert sent, "at least one reply must be picked"
    assert all(b - a >= 600 for a, b in pairwise(sent))
    for t in sent:
        assert sum(1 for s in sent if t <= s < t + 3600) <= 3
        assert sum(1 for s in sent if t <= s < t + 86400) <= 15
    assert all(age <= RULES.max_age_seconds for age in ages), "nothing older than the window is answered"

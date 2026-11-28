"""Per-person limits: per post, per day, per week, per post total, thread cooldown, ceilings, hashed key."""

from feedhelm_mcp.autoreply.commenter import commenter_key, entry_key
from feedhelm_mcp.autoreply.limits import (
    CEILING_PER_DAY,
    CEILING_PER_POST,
    CEILING_PER_WEEK,
    LimitOverrides,
    effective_policy,
    person_block,
)
from feedhelm_mcp.autoreply.model import AutoreplyPolicy, InboxRow, InboxState, Intent
from feedhelm_mcp.autoreply.policy import Pick, pick_next
from feedhelm_mcp.config.settings import Settings

NOW = 1_800_000_000.0
DAY = 86400
POLICY = AutoreplyPolicy.from_settings(Settings())


def row(cid: str, user: str = "ann", media: str = "1") -> InboxRow:
    return InboxRow(
        comment_id=cid,
        media_id=media,
        ig_user_id="9",
        username_key=user,
        text="x",
        text_len=1,
        text_sha=None,
        commented_at=NOW - 600,
        first_seen_at=NOW - 600,
        updated_at=NOW - 600,
        state=InboxState.MATCHED,
    )


def intent(ago: float, user: str = "ann", media: str = "1") -> Intent:
    return Intent(at=NOW - ago, tier="rules", username_key=user, media_id=media)


def test_the_commenter_key_is_stable_hashed_and_never_the_name() -> None:
    key = commenter_key("Ann_Smith")
    assert key is not None and key.startswith("ck_") and len(key) == 19
    assert key == commenter_key("ann_smith") == entry_key("@Ann_Smith ") == entry_key(key)
    assert "ann" not in key and commenter_key(None) is None and entry_key("not a name!!") is None


def test_defaults_are_conservative() -> None:
    assert (POLICY.per_user_per_post, POLICY.per_user_per_day, POLICY.per_user_per_week) == (1, 1, 3)
    assert POLICY.max_per_post == 5 and POLICY.thread_cooldown_seconds == 24 * 3600


def test_one_reply_per_person_per_post_by_default() -> None:
    assert person_block([intent(5 * 3600)], row("1"), NOW, POLICY) == "per_user_post"


def test_a_different_post_is_not_blocked_by_the_post_limit_but_by_the_day_limit() -> None:
    assert person_block([intent(3600, media="2")], row("1"), NOW, POLICY) == "per_user_day"


def test_the_day_limit_expires_after_a_day() -> None:
    wide = effective_policy(POLICY, LimitOverrides(per_post=2, per_day=2, cooldown_hours=1))
    assert person_block([intent(DAY + 10, media="2")], row("1"), NOW, wide) is None


def test_the_week_limit_counts_seven_days() -> None:
    wide = effective_policy(POLICY, LimitOverrides(per_post=2, per_day=3, per_week=2, cooldown_hours=1))
    used = [intent(2 * DAY, media="2"), intent(3 * DAY, media="3")]
    assert person_block(used, row("1", media="4"), NOW, wide) == "per_user_week"
    assert person_block(used[:1], row("1", media="4"), NOW, wide) is None


def test_thread_cooldown_applies_when_more_than_one_per_post_is_allowed() -> None:
    wide = effective_policy(POLICY, LimitOverrides(per_post=2, per_day=3, cooldown_hours=24))
    assert person_block([intent(3600)], row("1"), NOW, wide) == "thread_cooldown"
    assert person_block([intent(25 * 3600)], row("1"), NOW, wide) is None


def test_a_post_has_a_total_for_everyone() -> None:
    used = [intent(i * 7200, user=f"u{i}") for i in range(1, 6)]
    assert person_block(used, row("1", user="newbie"), NOW, POLICY) == "per_post_total"
    assert person_block(used, row("1", user="newbie", media="2"), NOW, POLICY) is None


def test_a_crashed_send_still_counts_because_intents_are_the_source() -> None:
    assert person_block([intent(60)], row("1"), NOW, POLICY) is not None


def test_overrides_are_clamped_to_the_ceilings() -> None:
    big = effective_policy(POLICY, LimitOverrides(per_post=99, per_day=99, per_week=99, max_per_post=99))
    assert (big.per_user_per_post, big.per_user_per_day, big.per_user_per_week) == (
        CEILING_PER_POST,
        CEILING_PER_DAY,
        CEILING_PER_WEEK,
    )
    assert big.max_per_post <= 10


def test_settings_above_the_ceiling_are_clamped_too() -> None:
    policy = AutoreplyPolicy.from_settings(Settings(autoreply_per_user_per_day=5))
    assert policy.per_user_per_day == CEILING_PER_DAY


def test_no_override_changes_nothing() -> None:
    assert effective_policy(POLICY, LimitOverrides()) == POLICY


def test_pick_next_skips_a_person_over_the_limit_and_picks_another() -> None:
    rows = [row("1", user="ann"), row("2", user="bob")]
    result = pick_next(
        rows, [intent(5 * 3600, user="ann"), intent(40 * 3600, user="x", media="9")], NOW, POLICY
    )
    assert isinstance(result, Pick) and result.row.comment_id == "2"


def test_depth_is_one_because_only_top_level_comments_are_collected() -> None:
    from feedhelm_mcp.autoreply.limits import MAX_REPLY_DEPTH

    assert MAX_REPLY_DEPTH == 1

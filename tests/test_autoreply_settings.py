"""Autoreply tunables: defaults, bounds, consistency (D-02, research pitfall 6)."""

import pytest
from pydantic import ValidationError

from feedhelm_mcp.config.capabilities import WRITE_CAPABILITIES
from feedhelm_mcp.config.settings import Settings

DEFAULTS = {
    "autoreply_cap_per_hour": 2,
    "autoreply_cap_per_day": 8,
    "autoreply_min_interval_minutes": 10,
    "autoreply_per_user_per_day": 1,
    "autoreply_max_age_hours": 24,
    "autoreply_poll_minutes": 15,
    "autoreply_max_media": 5,
    "autoreply_resolve_after_seconds": 120,
    "autoreply_unknown_after_seconds": 900,
    "autoreply_retention_days": 14,
    "autoreply_row_keep_days": 30,
    "autoreply_max_rows": 2000,
    "autoreply_ai_cap_per_hour": 1,
    "autoreply_ai_cap_per_day": 5,
    "autoreply_ai_min_interval_minutes": 30,
    "autoreply_ai_max_chars": 220,
}

BOUNDS = {
    "autoreply_cap_per_hour": (1, 6),
    "autoreply_cap_per_day": (1, 30),
    "autoreply_min_interval_minutes": (5, 120),
    "autoreply_per_user_per_day": (1, 5),
    "autoreply_max_age_hours": (1, 168),
    "autoreply_poll_minutes": (5, 240),
    "autoreply_max_media": (1, 10),
    "autoreply_resolve_after_seconds": (60, 600),
    "autoreply_unknown_after_seconds": (300, 3600),
    "autoreply_ai_max_chars": (40, 300),
}


def make(**kw: object) -> Settings:
    return Settings(**kw)  # type: ignore[arg-type]


def test_defaults_match_the_research_table() -> None:
    s = make()
    for name, value in DEFAULTS.items():
        assert getattr(s, name) == value, name
    assert s.autoreply_capabilities == []
    assert s.autoreply_ai_command is None


@pytest.mark.parametrize("name", sorted(BOUNDS))
def test_each_bound_rejects_one_below_and_one_above(name: str) -> None:
    low, high = BOUNDS[name]
    # The AI caps may not be looser than these, so move them with the edge value.
    compat = {
        "autoreply_cap_per_day": {"autoreply_ai_cap_per_day": 1},
        "autoreply_min_interval_minutes": {"autoreply_ai_min_interval_minutes": 120},
    }.get(name, {})
    make(**{name: low}, **compat)
    make(**{name: high}, **compat)
    for bad in (low - 1, high + 1):
        with pytest.raises(ValidationError):
            make(**{name: bad})


def test_row_keep_days_too_short_for_age_window_is_rejected() -> None:
    with pytest.raises(ValidationError, match="autoreply_row_keep_days"):
        make(autoreply_max_age_hours=168, autoreply_row_keep_days=7, autoreply_retention_days=7)


def test_retention_days_above_row_keep_days_is_rejected() -> None:
    with pytest.raises(ValidationError, match="autoreply_retention_days"):
        make(autoreply_retention_days=31, autoreply_row_keep_days=30)


def test_consistent_larger_retention_is_accepted() -> None:
    s = make(autoreply_max_age_hours=168, autoreply_row_keep_days=30, autoreply_retention_days=20)
    assert s.autoreply_row_keep_days == 30


@pytest.mark.parametrize(
    "extra",
    [
        {"autoreply_ai_cap_per_hour": 4},
        {"autoreply_ai_cap_per_day": 16},
        {"autoreply_ai_min_interval_minutes": 9},
        {"autoreply_cap_per_hour": 1, "autoreply_ai_cap_per_hour": 2},
    ],
)
def test_ai_caps_may_not_exceed_tier_one(extra: dict[str, int]) -> None:
    with pytest.raises(ValidationError, match="autoreply_ai"):
        make(**extra)


def test_capabilities_accept_only_the_ai_name() -> None:
    assert make(autoreply_capabilities=["auto_reply_ai"]).autoreply_capabilities == ["auto_reply_ai"]
    with pytest.raises(ValidationError):
        make(autoreply_capabilities=["comments"])


def test_write_capabilities_are_unchanged() -> None:
    assert WRITE_CAPABILITIES == ("publish", "comments", "messages", "delete", "collaboration")
    assert "auto_reply_ai" not in WRITE_CAPABILITIES
    with pytest.raises(ValidationError):
        make(write_capabilities=["auto_reply_ai"])

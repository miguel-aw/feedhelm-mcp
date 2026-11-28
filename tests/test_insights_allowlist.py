"""Pure per-version media metric allowlist: no HTTP."""

import pytest

from feedhelm_mcp.services.insights_rules import (
    ALLOWLIST_VERSION,
    MEDIA_RULES,
    REMOVED_MEDIA_METRICS,
    allowlist_for,
    prefilter,
    select_media_metrics,
)

V = "v27.0"
NON_DEFAULT = [
    "crossposted_views",
    "facebook_views",
    "total_likes",
    "total_comments",
    "total_views",
    "profile_activity",
    "navigation",
    "reels_skip_rate",
    "ig_reels_video_view_total_time",
]


def test_default_reels() -> None:
    assert select_media_metrics(None, "REELS", V).send == (
        "reach",
        "views",
        "likes",
        "comments",
        "saved",
        "shares",
        "reposts",
        "total_interactions",
        "ig_reels_avg_watch_time",
    )


def test_default_feed() -> None:
    assert select_media_metrics(None, "FEED", V).send == (
        "reach",
        "views",
        "likes",
        "comments",
        "saved",
        "shares",
        "reposts",
        "total_interactions",
        "follows",
        "profile_visits",
    )


def test_default_story() -> None:
    assert select_media_metrics(None, "STORY", V).send == (
        "reach",
        "views",
        "shares",
        "reposts",
        "total_interactions",
        "follows",
        "profile_visits",
        "replies",
        "link_clicks",
    )


def test_empty_list_like_none() -> None:
    assert select_media_metrics([], "FEED", V).send == select_media_metrics(None, "FEED", V).send


@pytest.mark.parametrize("name", NON_DEFAULT)
@pytest.mark.parametrize("product_type", ["FEED", "REELS", "STORY"])
def test_non_default_never_in_default(name: str, product_type: str) -> None:
    assert name not in select_media_metrics(None, product_type, V).send  # type: ignore[arg-type]


def test_non_default_allowed_when_asked() -> None:
    assert select_media_metrics(["reels_skip_rate"], "REELS", V).send == ("reels_skip_rate",)
    assert select_media_metrics(["navigation"], "STORY", V).send == ("navigation",)
    assert select_media_metrics(["facebook_views"], "FEED", V).send == ("facebook_views",)


def test_removed_refused_with_replacement() -> None:
    selection = select_media_metrics(["impressions", "views"], "FEED", V)
    assert selection.send == ("views",)
    [refused] = selection.refused
    assert (refused.name, refused.reason, refused.replacement) == ("impressions", "removed", "views")


@pytest.mark.parametrize("name", sorted(REMOVED_MEDIA_METRICS))
@pytest.mark.parametrize("product_type", ["FEED", "REELS", "STORY"])
@pytest.mark.parametrize("version", ["v20.0", "v27.0", "v28.0"])
def test_every_removed_metric_refused(name: str, product_type: str, version: str) -> None:
    selection = select_media_metrics([name], product_type, version)  # type: ignore[arg-type]
    assert selection.send == ()
    assert selection.refused[0].reason == "removed"


def test_removed_not_in_any_rule() -> None:
    for rules in MEDIA_RULES.values():
        assert not {r.name for r in rules} & set(REMOVED_MEDIA_METRICS)


def test_wrong_type_and_unknown() -> None:
    selection = select_media_metrics(["likes", "bogus"], "STORY", V)
    assert selection.send == ()
    reasons = {r.name: r.reason for r in selection.refused}
    assert reasons == {"likes": "not_for_this_post_type", "bogus": "unknown"}


def test_lowercased_and_deduplicated() -> None:
    assert select_media_metrics(["Reach", "reach", "REACH"], "FEED", V).send == ("reach",)


def test_only_bad_names_send_nothing() -> None:
    assert select_media_metrics(["impressions", "bogus"], "REELS", V).send == ()


def test_versions() -> None:
    assert ALLOWLIST_VERSION == "v27.0"
    assert allowlist_for("v27.0")[0] == "v27.0"
    version, rules = allowlist_for("v28.0")
    assert version == "v27.0"
    assert rules == MEDIA_RULES["v27.0"]
    assert select_media_metrics(None, "FEED", "v28.0").newer_than_allowlist is True
    assert select_media_metrics(None, "FEED", "v27.0").newer_than_allowlist is False
    old = select_media_metrics(None, "FEED", "v20.0")
    assert old.newer_than_allowlist is False
    assert old.table_version == "v27.0"


def test_too_many_names() -> None:
    with pytest.raises(ValueError, match="30"):
        select_media_metrics([f"m{i}" for i in range(31)], "FEED", V)


def test_facebook_login_only_metrics() -> None:
    allowed = select_media_metrics(["total_likes"], "FEED", V, facebook_login=True)
    assert allowed.send == ("total_likes",)
    denied = select_media_metrics(["total_likes"], "FEED", V, facebook_login=False)
    assert denied.send == ()
    assert denied.refused[0].reason == "unknown"


def test_prefilter() -> None:
    result = prefilter(["impressions", "bogus", "reach"])
    assert {r.name: r.reason for r in result} == {"impressions": "removed", "bogus": "unknown"}


# ---- account-level rules (03-08) ----

from datetime import UTC, datetime  # noqa: E402

from feedhelm_mcp.services.insights_rules import (  # noqa: E402
    ACCOUNT_MAX_DAYS,
    ACCOUNT_RULES,
    REMOVED_ACCOUNT_METRICS,
    account_window,
    demographics_request,
    select_account_metrics,
)

ACCOUNT_DEFAULT = ("reach", "views", "accounts_engaged", "total_interactions")


def test_account_default_selection() -> None:
    sel = select_account_metrics(None, breakdown=None, version=V)
    assert sel.send == ACCOUNT_DEFAULT
    assert sel.refused == ()
    assert sel.table_version == "v27.0"
    assert sel.newer_than_allowlist is False


def test_account_removed_metrics_refused() -> None:
    sel = select_account_metrics(
        ["impressions", "profile_views", "website_clicks", "reach"], breakdown=None, version=V
    )
    assert sel.send == ("reach",)
    by = {r.name: r for r in sel.refused}
    assert set(by) == {"impressions", "profile_views", "website_clicks"}
    assert all(r.reason == "removed" for r in sel.refused)
    assert by["impressions"].replacement == "views"


@pytest.mark.parametrize(
    "name",
    [
        "impressions",
        "profile_views",
        "website_clicks",
        "email_contacts",
        "get_direction_clicks",
        "text_message_clicks",
        "phone_call_clicks",
        "audience_gender_age",
        "audience_locale",
        "audience_country",
        "audience_city",
    ],
)
def test_every_removed_account_metric_refused(name: str) -> None:
    assert name in REMOVED_ACCOUNT_METRICS
    sel = select_account_metrics([name], breakdown=None, version=V)
    assert sel.send == ()
    assert sel.refused[0].reason == "removed"


@pytest.mark.parametrize("name", ["follower_count", "online_followers", "nonsense"])
def test_account_unknown_refused(name: str) -> None:
    sel = select_account_metrics([name], breakdown=None, version=V)
    assert sel.send == ()
    assert sel.refused[0].reason == "unknown"


@pytest.mark.parametrize("name", ["follower_demographics", "engaged_audience_demographics"])
def test_demographics_not_in_regular_selection(name: str) -> None:
    sel = select_account_metrics([name], breakdown=None, version=V)
    assert sel.send == ()
    assert sel.refused[0].reason == "use_demographics"


def test_breakdown_filters_defaults() -> None:
    sel = select_account_metrics(None, breakdown="media_product_type", version=V)
    assert sel.send == ("reach", "views", "total_interactions")
    assert [(r.name, r.reason) for r in sel.refused] == [("accounts_engaged", "breakdown_not_supported")]


def test_breakdown_contact_button_type() -> None:
    ok = select_account_metrics(["profile_links_taps"], breakdown="contact_button_type", version=V)
    assert ok.send == ("profile_links_taps",)
    bad = select_account_metrics(["reach"], breakdown="contact_button_type", version=V)
    assert bad.send == ()
    assert bad.refused[0].reason == "breakdown_not_supported"


def test_account_newer_version_flagged() -> None:
    sel = select_account_metrics(None, breakdown=None, version="v99.0")
    assert sel.send == ACCOUNT_DEFAULT
    assert sel.newer_than_allowlist is True


def test_account_rules_shape() -> None:
    rules = {r.name: r for r in ACCOUNT_RULES["v27.0"]}
    assert rules["follower_demographics"].period == "lifetime"
    assert rules["follower_demographics"].demographics is True
    assert rules["reach"].period == "day"
    assert "total_value" in rules["reach"].metric_types
    assert sum(r.default for r in rules.values()) == 4


def test_demographics_request_followers() -> None:
    req = demographics_request("followers", "age", "this_month")
    assert req.metric == "follower_demographics"
    assert req.period == "lifetime"
    assert req.metric_type == "total_value"
    assert req.breakdown == "age"
    assert req.timeframe == "this_month"


def test_demographics_request_engaged() -> None:
    assert demographics_request("engaged_audience", "country", "this_week").metric == (
        "engaged_audience_demographics"
    )


def test_demographics_bad_timeframe_or_breakdown() -> None:
    with pytest.raises(ValueError):
        demographics_request("followers", "age", "last_year")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        demographics_request("followers", "media_product_type", "this_week")  # type: ignore[arg-type]


def test_account_window() -> None:
    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    since, until = account_window(now, 7)
    assert until == int(now.timestamp())
    assert since == until - 7 * 86400


@pytest.mark.parametrize("days", [0, -1, ACCOUNT_MAX_DAYS + 1])
def test_account_window_bounds(days: int) -> None:
    with pytest.raises(ValueError):
        account_window(datetime(2026, 11, 20, tzinfo=UTC), days)


def test_media_allowlist_unchanged_by_account_rules() -> None:
    assert "accounts_engaged" not in {r.name for r in MEDIA_RULES["v27.0"]}

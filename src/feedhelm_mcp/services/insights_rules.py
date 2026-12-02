"""Pure per-version allowlist of media insight metrics. No HTTP, no i18n.

Transcribed from Meta's Media Insights reference and the Instagram Platform changelog, checked
2026-11-20 and re-read 2026-12-02 for v27.0. The table is chosen by (major, minor): a newer Graph
version than the latest table reuses it and is flagged so the person knows the list may be outdated.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

type ProductType = Literal["FEED", "REELS", "STORY"]
type RefusalReason = Literal[
    "removed", "unknown", "not_for_this_post_type", "breakdown_not_supported", "use_demographics"
]
type Breakdown = Literal["media_product_type", "follow_type", "follower_type", "contact_button_type"]
type DemographicBreakdown = Literal["age", "city", "country", "gender"]
type MediaBreakdown = Literal["action_type", "story_navigation_action_type"]
type Timeframe = Literal["this_week", "this_month"]
type Audience = Literal["followers", "engaged_audience"]

MAX_METRICS: Final = 30
# Conservative choice: Meta errors outside this window map to an ordinary Graph error.
ACCOUNT_MAX_DAYS: Final = 30
_DAY_SECONDS: Final = 86400
ALLOWLIST_VERSION: Final = "v27.0"
_VERSION: Final = re.compile(r"^v(\d+)\.(\d+)$")

_F: Final = frozenset[ProductType]({"FEED"})
_R: Final = frozenset[ProductType]({"REELS"})
_S: Final = frozenset[ProductType]({"STORY"})
_FR: Final = _F | _R
_FS: Final = _F | _S
_RS: Final = _R | _S
_ALL: Final = _F | _R | _S


@dataclass(frozen=True)
class MetricRule:
    name: str
    product_types: frozenset[ProductType]
    default: bool
    facebook_login_only: bool = False


@dataclass(frozen=True)
class RefusedName:
    name: str
    reason: RefusalReason
    replacement: str | None = None


@dataclass(frozen=True)
class MetricSelection:
    send: tuple[str, ...]
    refused: tuple[RefusedName, ...]
    table_version: str
    newer_than_allowlist: bool


MEDIA_RULES: Final[Mapping[str, tuple[MetricRule, ...]]] = {
    "v27.0": (
        MetricRule("reach", _ALL, True),
        MetricRule("views", _ALL, True),
        MetricRule("likes", _FR, True),
        MetricRule("comments", _FR, True),
        MetricRule("saved", _FR, True),
        MetricRule("shares", _ALL, True),
        MetricRule("reposts", _ALL, True),
        MetricRule("total_interactions", _ALL, True),
        MetricRule("follows", _FS, True),
        MetricRule("profile_visits", _FS, True),
        MetricRule("profile_activity", _FS, False),
        MetricRule("ig_reels_avg_watch_time", _R, True),
        MetricRule("ig_reels_video_view_total_time", _R, False),
        MetricRule("reels_skip_rate", _R, False),
        MetricRule("replies", _S, True),
        MetricRule("navigation", _S, False),
        MetricRule("link_clicks", _S, True),
        MetricRule("crossposted_views", _R, False),
        MetricRule("facebook_views", _ALL, False),
        MetricRule("total_likes", _FR, False, facebook_login_only=True),
        MetricRule("total_comments", _FR, False, facebook_login_only=True),
        MetricRule("total_views", _ALL, False, facebook_login_only=True),
    ),
}

# Meta's media insights reference: each breakdown works with exactly one metric.
MEDIA_BREAKDOWN_METRICS: Final[Mapping[str, str]] = {
    "action_type": "profile_activity",
    "story_navigation_action_type": "navigation",
}

REMOVED_MEDIA_METRICS: Final[Mapping[str, str | None]] = {
    "impressions": "views",
    "plays": "views",
    "clips_replays_count": "views",
    "ig_reels_aggregated_all_plays_count": "views",
    "video_views": "views",
    "carousel_album_impressions": "views",
    "carousel_album_reach": None,
    "carousel_album_engagement": None,
    "carousel_album_saved": None,
    "carousel_album_video_views": "views",
    "taps_forward": None,
    "taps_back": None,
    "exits": None,
    "engagement": None,
}


@dataclass(frozen=True)
class AccountMetricRule:
    name: str
    period: Literal["day", "lifetime"]
    metric_types: frozenset[str]
    breakdowns: frozenset[str]
    default: bool
    demographics: bool = False


@dataclass(frozen=True)
class DemographicsRequest:
    metric: str
    period: Literal["lifetime"]
    metric_type: Literal["total_value"]
    breakdown: DemographicBreakdown
    timeframe: Timeframe


_TV: Final = frozenset({"total_value"})
_TV_TS: Final = frozenset({"total_value", "time_series"})
_NONE: Final = frozenset[str]()
_MPT: Final = frozenset({"media_product_type"})
_DEMO_BREAKDOWNS: Final = frozenset({"age", "city", "country", "gender"})

# Source: IG User Insights reference (v27.0), verified 2026-11-20.
ACCOUNT_RULES: Final[Mapping[str, tuple[AccountMetricRule, ...]]] = {
    "v27.0": (
        AccountMetricRule("reach", "day", _TV_TS, frozenset({"media_product_type", "follow_type"}), True),
        AccountMetricRule("views", "day", _TV, frozenset({"follower_type", "media_product_type"}), True),
        AccountMetricRule("accounts_engaged", "day", _TV, _NONE, True),
        AccountMetricRule("total_interactions", "day", _TV, _MPT, True),
        AccountMetricRule("likes", "day", _TV, _MPT, False),
        AccountMetricRule("comments", "day", _TV, _MPT, False),
        AccountMetricRule("saves", "day", _TV, _MPT, False),
        AccountMetricRule("shares", "day", _TV, _MPT, False),
        AccountMetricRule("replies", "day", _TV, _NONE, False),
        AccountMetricRule("reposts", "day", _TV, _NONE, False),
        AccountMetricRule("profile_links_taps", "day", _TV, frozenset({"contact_button_type"}), False),
        AccountMetricRule("follows_and_unfollows", "day", _TV, frozenset({"follow_type"}), False),
        AccountMetricRule("follower_demographics", "lifetime", _TV, _DEMO_BREAKDOWNS, False, True),
        AccountMetricRule("engaged_audience_demographics", "lifetime", _TV, _DEMO_BREAKDOWNS, False, True),
    ),
}

REMOVED_ACCOUNT_METRICS: Final[Mapping[str, str | None]] = {
    "impressions": "views",
    "profile_views": None,
    "website_clicks": None,
    "email_contacts": None,
    "get_direction_clicks": None,
    "text_message_clicks": None,
    "phone_call_clicks": None,
    "audience_gender_age": None,
    "audience_locale": None,
    "audience_country": None,
    "audience_city": None,
}

_TIMEFRAMES: Final = frozenset({"this_week", "this_month"})


def _parse(version: str) -> tuple[int, int]:
    match = _VERSION.match(version)
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def allowlist_for(version: str) -> tuple[str, tuple[MetricRule, ...]]:
    """Newest table not newer than `version`; if all are newer, the oldest table."""
    ordered = sorted(MEDIA_RULES, key=_parse)
    wanted = _parse(version)
    chosen = ordered[0]
    for candidate in ordered:
        if _parse(candidate) <= wanted:
            chosen = candidate
    return chosen, MEDIA_RULES[chosen]


def _account_table(version: str) -> tuple[str, tuple[AccountMetricRule, ...]]:
    ordered = sorted(ACCOUNT_RULES, key=_parse)
    wanted = _parse(version)
    chosen = ordered[0]
    for candidate in ordered:
        if _parse(candidate) <= wanted:
            chosen = candidate
    return chosen, ACCOUNT_RULES[chosen]


def _normalize(requested: Sequence[str]) -> list[str]:
    if len(requested) > MAX_METRICS:
        raise ValueError(f"at most {MAX_METRICS} metrics per request")
    names: list[str] = []
    for raw in requested:
        name = raw.strip().lower()
        if name and name not in names:
            names.append(name)
    return names


def _removed(name: str) -> RefusedName:
    return RefusedName(name, "removed", REMOVED_MEDIA_METRICS[name])


def prefilter(requested: Sequence[str]) -> tuple[RefusedName, ...]:
    """Refuse removed and unknown names without knowing the post type."""
    known = {rule.name for rules in MEDIA_RULES.values() for rule in rules}
    refused: list[RefusedName] = []
    for name in _normalize(requested):
        if name in REMOVED_MEDIA_METRICS:
            refused.append(_removed(name))
        elif name not in known:
            refused.append(RefusedName(name, "unknown"))
    return tuple(refused)


def _breakdown_selection(
    requested: Sequence[str] | None,
    product_type: ProductType,
    breakdown: str,
    by_name: Mapping[str, MetricRule],
) -> tuple[list[str], list[RefusedName]]:
    """With a breakdown only its one metric is sent; any other asked-for metric is refused."""
    metric = MEDIA_BREAKDOWN_METRICS[breakdown]
    send: list[str] = []
    refused: list[RefusedName] = []
    for name in _normalize(requested) if requested else [metric]:
        rule = by_name.get(name)
        if name in REMOVED_MEDIA_METRICS:
            refused.append(_removed(name))
        elif rule is None:
            refused.append(RefusedName(name, "unknown"))
        elif product_type not in rule.product_types:
            refused.append(RefusedName(name, "not_for_this_post_type"))
        elif name != metric:
            refused.append(RefusedName(name, "breakdown_not_supported"))
        else:
            send.append(name)
    return send, refused


def select_media_metrics(
    requested: Sequence[str] | None,
    product_type: ProductType,
    version: str,
    *,
    facebook_login: bool = True,
    breakdown: MediaBreakdown | None = None,
) -> MetricSelection:
    """Pick the metrics to send. Metrics marked facebook_login_only are refused as "unknown"
    when the person uses Instagram Login (facebook_login False), since Meta serves them there."""
    table_version, rules = allowlist_for(version)
    newer = _parse(version) > _parse(table_version)
    by_name = {rule.name: rule for rule in rules if not rule.facebook_login_only or facebook_login}
    if breakdown is not None:
        send_b, refused_b = _breakdown_selection(requested, product_type, breakdown, by_name)
        return MetricSelection(tuple(send_b), tuple(refused_b), table_version, newer)
    if not requested:
        send = tuple(
            rule.name
            for rule in rules
            if rule.default and product_type in rule.product_types and rule.name in by_name
        )
        return MetricSelection(send, (), table_version, newer)
    send_list: list[str] = []
    refused: list[RefusedName] = []
    for name in _normalize(requested):
        rule = by_name.get(name)
        if name in REMOVED_MEDIA_METRICS:
            refused.append(_removed(name))
        elif rule is None:
            refused.append(RefusedName(name, "unknown"))
        elif product_type not in rule.product_types:
            refused.append(RefusedName(name, "not_for_this_post_type"))
        else:
            send_list.append(name)
    return MetricSelection(tuple(send_list), tuple(refused), table_version, newer)


def allowed_media_metrics(
    product_type: ProductType, version: str, *, facebook_login: bool = True
) -> tuple[str, ...]:
    """Every metric name this server asks Meta for on this kind of post, for the refusal message."""
    _, rules = allowlist_for(version)
    return tuple(
        rule.name
        for rule in rules
        if product_type in rule.product_types and (facebook_login or not rule.facebook_login_only)
    )


def allowed_account_metrics(version: str) -> tuple[str, ...]:
    """Account metric names for the daily totals request (the demographics have their own parameter)."""
    _, rules = _account_table(version)
    return tuple(rule.name for rule in rules if not rule.demographics)


def select_account_metrics(
    requested: Sequence[str] | None, *, breakdown: Breakdown | None, version: str
) -> MetricSelection:
    """Pick account metrics for the daily total_value request. Demographics are never selected here."""
    table_version, rules = _account_table(version)
    newer = _parse(version) > _parse(table_version)
    by_name = {rule.name: rule for rule in rules}
    names = [rule.name for rule in rules if rule.default] if not requested else _normalize(requested)
    send: list[str] = []
    refused: list[RefusedName] = []
    for name in names:
        rule = by_name.get(name)
        if name in REMOVED_ACCOUNT_METRICS:
            refused.append(RefusedName(name, "removed", REMOVED_ACCOUNT_METRICS[name]))
        elif rule is None:
            refused.append(RefusedName(name, "unknown"))
        elif rule.demographics:
            refused.append(RefusedName(name, "use_demographics"))
        elif breakdown is not None and breakdown not in rule.breakdowns:
            refused.append(RefusedName(name, "breakdown_not_supported"))
        else:
            send.append(name)
    return MetricSelection(tuple(send), tuple(refused), table_version, newer)


def demographics_request(
    audience: Audience, breakdown: DemographicBreakdown, timeframe: Timeframe
) -> DemographicsRequest:
    if timeframe not in _TIMEFRAMES:
        raise ValueError("timeframe must be this_week or this_month")
    if breakdown not in _DEMO_BREAKDOWNS:
        raise ValueError("breakdown must be age, city, country or gender")
    metric = "follower_demographics" if audience == "followers" else "engaged_audience_demographics"
    return DemographicsRequest(metric, "lifetime", "total_value", breakdown, timeframe)


def account_window(now: datetime, days: int) -> tuple[int, int]:
    if not 1 <= days <= ACCOUNT_MAX_DAYS:
        raise ValueError(f"days must be between 1 and {ACCOUNT_MAX_DAYS}")
    until = int(now.timestamp())
    return until - days * _DAY_SECONDS, until

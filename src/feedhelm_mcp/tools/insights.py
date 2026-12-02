"""get_media_insights: experimental, read-only post metrics through the versioned allowlist."""

from typing import Annotated, Literal

from pydantic import Field

from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.services.insights import (
    AccountInsights,
    MediaInsights,
    read_account_insights,
    read_media_insights,
)
from feedhelm_mcp.services.insights_rules import (
    ACCOUNT_MAX_DAYS,
    MAX_METRICS,
    Breakdown,
    DemographicBreakdown,
    MediaBreakdown,
    ProductType,
    allowed_account_metrics,
    allowed_media_metrics,
)
from feedhelm_mcp.services.media import FACEBOOK_LOGIN_HOST
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import NumericId
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.shapes import METRIC, SHORT_SCHEMA_MAX
from feedhelm_mcp.tools.spec import ToolSpec

MetricName = Annotated[str, Field(max_length=SHORT_SCHEMA_MAX), METRIC]

DESCRIPTION = describe(
    "Shows numbers for one post (reach, views, likes, comments and similar) for the right kind of "
    "post. Pass metrics to choose (for a Story: replies, navigation, link_clicks; Facebook Login also "
    "has total_views, total_likes and total_comments); removed or unknown metrics are refused with "
    "the list of allowed ones. breakdown splits profile_activity (action_type) or a Story's "
    "navigation (story_navigation_action_type). Numbers can take up to 48 hours to appear and are "
    "never reported as 0 when missing.",
    experimental=True,
)


ACCOUNT_DESCRIPTION = describe(
    "Shows daily totals for your whole account over the last 1 to 30 days (default 7): reach, views, "
    "accounts engaged and interactions. Optionally split one of them with breakdown, or ask for an "
    "audience breakdown (age, city, country or gender), which needs at least 100 followers. Removed "
    "metrics such as impressions are refused with a replacement.",
    experimental=True,
)


class AccountInsightsResult(AccountInsights):
    notes: list[str]


def _account_notes(rt: ReadRuntime, insights: AccountInsights) -> list[str]:
    notes: list[str] = []
    if insights.refused:
        names = ", ".join(allowed_account_metrics(rt.settings.graph_version))
        notes.append(t("tool.insights.allowed_account", rt.lang, metrics=names))
    if any(r.reason == "removed" for r in insights.refused):
        notes.append(t("tool.insights.use_views", rt.lang))
    if any(v.status == "no_data_yet" for v in insights.values):
        notes.append(t("tool.insights.no_data_yet", rt.lang))
    if insights.demographics is not None and insights.demographics.status == "no_data_yet":
        notes.append(t("tool.account_insights.demographics_min_followers", rt.lang))
    if insights.newer_than_allowlist:
        notes.append(t("tool.insights.newer_version", rt.lang))
    return notes


class MediaInsightsResult(MediaInsights):
    notes: list[str]


def _notes(rt: ReadRuntime, insights: MediaInsights) -> list[str]:
    notes: list[str] = []
    if insights.refused and insights.product_type is not None:
        names = ", ".join(
            allowed_media_metrics(
                insights.product_type,
                rt.settings.graph_version,
                facebook_login=rt.settings.graph_host == FACEBOOK_LOGIN_HOST,
            )
        )
        notes.append(
            t("tool.insights.allowed_media", rt.lang, product_type=insights.product_type, metrics=names)
        )
    if any(r.reason == "removed" for r in insights.refused):
        notes.append(t("tool.insights.use_views", rt.lang))
    if insights.data_delayed:
        notes.append(t("tool.insights.no_data_yet", rt.lang))
    if insights.not_enough_viewers:
        notes.append(t("tool.insights.not_enough_viewers", rt.lang))
    if insights.newer_than_allowlist:
        notes.append(t("tool.insights.newer_version", rt.lang))
    return notes


def insights_specs(rt: ReadRuntime) -> list[ToolSpec]:
    async def get_media_insights(
        media_id: NumericId,
        product_type: ProductType | None = None,
        metrics: Annotated[list[MetricName] | None, Field(max_length=MAX_METRICS)] = None,
        breakdown: MediaBreakdown | None = None,
    ) -> MediaInsightsResult:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        insights = await read_media_insights(
            client,
            media_id,
            ig_user_id=ig_user_id,
            host=rt.settings.graph_host,
            version=rt.settings.graph_version,
            requested=metrics,
            product_type=product_type,
            breakdown=breakdown,
        )
        return MediaInsightsResult(**insights.model_dump(), notes=_notes(rt, insights))

    async def get_account_insights(
        days: Annotated[int, Field(ge=1, le=ACCOUNT_MAX_DAYS)] = 7,
        metrics: Annotated[list[MetricName] | None, Field(max_length=MAX_METRICS)] = None,
        breakdown: Breakdown | None = None,
        demographics: DemographicBreakdown | None = None,
        audience: Literal["followers", "engaged_audience"] = "followers",
        timeframe: Literal["this_week", "this_month"] = "this_month",
    ) -> AccountInsightsResult:
        client = rt.client()
        ig_user_id = rt.require_ig_user_id()
        insights = await read_account_insights(
            client,
            ig_user_id,
            now=rt.now(),
            days=days,
            version=rt.settings.graph_version,
            requested=metrics,
            breakdown=breakdown,
            demographics=demographics,
            audience=audience,
            timeframe=timeframe,
        )
        return AccountInsightsResult(**insights.model_dump(), notes=_account_notes(rt, insights))

    return [
        ToolSpec(
            name="get_media_insights",
            title=title("Post insights", experimental=True),
            description=DESCRIPTION,
            fn=get_media_insights,
            experimental=True,
            permission="instagram_manage_insights",
        ),
        ToolSpec(
            name="get_account_insights",
            title=title("Account insights", experimental=True),
            description=ACCOUNT_DESCRIPTION,
            fn=get_account_insights,
            experimental=True,
            permission="instagram_manage_insights",
        ),
    ]

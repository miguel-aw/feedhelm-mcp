"""Media insights: pick the post type, filter metrics through the allowlist, read once.

At most two paced GETs per call (the type read, then insights) and zero when every requested
metric is refused locally. Absent values are reported as "no_data_yet", never as 0. No i18n.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.services.insights_rules import (
    ALLOWLIST_VERSION,
    Audience,
    Breakdown,
    DemographicBreakdown,
    MediaBreakdown,
    ProductType,
    RefusalReason,
    Timeframe,
    account_window,
    demographics_request,
    prefilter,
    select_account_metrics,
    select_media_metrics,
)
from feedhelm_mcp.services.media import FACEBOOK_LOGIN_HOST
from feedhelm_mcp.services.reader import GraphReader

NOT_ENOUGH_VIEWERS_CODE: Final = 10
_PRODUCT_TYPES: Final[frozenset[str]] = frozenset({"FEED", "REELS", "STORY"})
_GUESS: Final[Mapping[str, ProductType]] = {"VIDEO": "REELS", "IMAGE": "FEED", "CAROUSEL_ALBUM": "FEED"}


MAX_DEMOGRAPHIC_ROWS: Final = 45
MAX_DIMENSION_CHARS: Final = 100


class BreakdownRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension: str
    value: int


class InsightValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    value: int | None
    status: Literal["ok", "no_data_yet"]
    breakdown_rows: list[BreakdownRow] | None = None


class RefusedMetric(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    reason: RefusalReason
    replacement: str | None = None


class MediaInsights(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    media_id: str
    product_type: ProductType | None
    product_type_guessed: bool
    allowlist_version: str
    graph_version: str
    newer_than_allowlist: bool
    values: list[InsightValue]
    refused: list[RefusedMetric]
    not_enough_viewers: bool
    data_delayed: bool


def _rows(total: Mapping[str, Any], limit: int) -> list[BreakdownRow]:
    blocks = total.get("breakdowns")
    rows: list[BreakdownRow] = []
    if not isinstance(blocks, list) or not blocks or not isinstance(blocks[0], Mapping):
        return rows
    results = blocks[0].get("results")
    if not isinstance(results, list):
        return rows
    for result in results:
        if len(rows) >= limit:
            break
        if not isinstance(result, Mapping):
            continue
        keys = result.get("dimension_values")
        value = result.get("value")
        if not isinstance(keys, list) or not isinstance(value, int) or isinstance(value, bool):
            continue
        label = ",".join(str(k) for k in keys)[:MAX_DIMENSION_CHARS]
        rows.append(BreakdownRow(dimension=label, value=value))
    return rows


def _total(row: Mapping[str, Any]) -> Mapping[str, Any]:
    total = row.get("total_value")
    return total if isinstance(total, Mapping) else {}


def _metric_value(row: Mapping[str, Any]) -> int | None:
    candidates: list[object] = []
    values = row.get("values")
    if isinstance(values, list) and values and isinstance(values[0], Mapping):
        candidates.append(values[0].get("value"))
    total = row.get("total_value")
    if isinstance(total, Mapping):
        candidates.append(total.get("value"))
    for candidate in candidates:
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            return candidate
    return None


def parse_values(
    body: Mapping[str, Any], sent: Sequence[str], *, breakdown: bool = False
) -> list[InsightValue]:
    rows = body.get("data")
    found: dict[str, Mapping[str, Any]] = {}
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, Mapping) and isinstance(row.get("name"), str):
                found[row["name"]] = row
    values: list[InsightValue] = []
    for name in sent:
        row = found.get(name)
        value = _metric_value(row) if row is not None else None
        values.append(
            InsightValue(
                name=name,
                value=value,
                status="ok" if value is not None else "no_data_yet",
                breakdown_rows=_rows(_total(row), MAX_DEMOGRAPHIC_ROWS) if breakdown and row else None,
            )
        )
    return values


async def _resolve_type(
    reader: GraphReader, media_id: str, ig_user_id: str, host: str
) -> tuple[ProductType | None, bool]:
    fields = "media_type,media_product_type" if host == FACEBOOK_LOGIN_HOST else "media_type"
    response = await reader.get(media_id, params={"fields": fields}, account_key=ig_user_id)
    declared = response.data.get("media_product_type")
    if isinstance(declared, str) and declared in _PRODUCT_TYPES:
        return declared, False  # type: ignore[return-value]
    guess = _GUESS.get(str(response.data.get("media_type")))
    return guess, guess is not None


async def read_media_insights(
    reader: GraphReader,
    media_id: str,
    *,
    ig_user_id: str,
    host: str,
    version: str,
    requested: Sequence[str] | None,
    product_type: ProductType | None,
    breakdown: MediaBreakdown | None = None,
) -> MediaInsights:
    def build(**kw: Any) -> MediaInsights:
        base: dict[str, Any] = {
            "media_id": media_id,
            "product_type": product_type,
            "product_type_guessed": False,
            "allowlist_version": ALLOWLIST_VERSION,
            "graph_version": version,
            "newer_than_allowlist": False,
            "values": [],
            "refused": [],
            "not_enough_viewers": False,
            "data_delayed": False,
        }
        return MediaInsights.model_validate({**base, **kw})

    early = [
        RefusedMetric(name=r.name, reason=r.reason, replacement=r.replacement)
        for r in prefilter(requested or [])
    ]
    wanted = {m.strip().lower() for m in requested or [] if m.strip()}
    if wanted and len(early) == len(wanted):
        return build(refused=early)

    guessed = False
    resolved = product_type
    if resolved is None:
        resolved, guessed = await _resolve_type(reader, media_id, ig_user_id, host)
    if resolved is None:
        return build(refused=early, product_type_guessed=False)

    selection = select_media_metrics(
        requested, resolved, version, facebook_login=host == FACEBOOK_LOGIN_HOST, breakdown=breakdown
    )
    refused = [
        RefusedMetric(name=r.name, reason=r.reason, replacement=r.replacement) for r in selection.refused
    ]
    common = {
        "product_type": resolved,
        "product_type_guessed": guessed,
        "allowlist_version": selection.table_version,
        "newer_than_allowlist": selection.newer_than_allowlist,
        "refused": refused,
    }
    if not selection.send:
        return build(**common)
    try:
        params: dict[str, str] = {"metric": ",".join(selection.send)}
        if breakdown is not None:
            params["breakdown"] = breakdown
        response = await reader.get(media_id, "insights", params=params, account_key=ig_user_id)
    except GraphError as err:
        if resolved == "STORY" and err.code == NOT_ENOUGH_VIEWERS_CODE:
            return build(not_enough_viewers=True, **common)
        raise
    values = parse_values(response.data, selection.send, breakdown=breakdown is not None)
    return build(values=values, data_delayed=any(v.status == "no_data_yet" for v in values), **common)


class AccountInsightValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    value: int | None
    status: Literal["ok", "no_data_yet"]
    breakdown_rows: list[BreakdownRow] | None = None


class DemographicsResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    metric: str
    breakdown: str
    timeframe: str
    status: Literal["ok", "no_data_yet"]
    rows: list[BreakdownRow]


class AccountInsights(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ig_user_id: str
    since: datetime
    until: datetime
    allowlist_version: str
    graph_version: str
    newer_than_allowlist: bool
    values: list[AccountInsightValue]
    refused: list[RefusedMetric]
    demographics: DemographicsResult | None


def parse_account_values(
    body: Mapping[str, Any], sent: Sequence[str], *, breakdown: bool
) -> list[AccountInsightValue]:
    rows = body.get("data")
    found: dict[str, Mapping[str, Any]] = {}
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, Mapping) and isinstance(row.get("name"), str):
                found[row["name"]] = _total(row)
    values: list[AccountInsightValue] = []
    for name in sent:
        total = found.get(name, {})
        raw = total.get("value")
        value = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
        values.append(
            AccountInsightValue(
                name=name,
                value=value,
                status="ok" if value is not None else "no_data_yet",
                breakdown_rows=_rows(total, MAX_DEMOGRAPHIC_ROWS) if breakdown and total else None,
            )
        )
    return values


def _utc(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC)


async def read_account_insights(
    reader: GraphReader,
    ig_user_id: str,
    *,
    now: datetime,
    days: int,
    version: str,
    requested: Sequence[str] | None,
    breakdown: Breakdown | None,
    demographics: DemographicBreakdown | None,
    audience: Audience,
    timeframe: Timeframe,
) -> AccountInsights:
    """At most two GETs: the daily totals, then (opt-in) lifetime demographics."""
    since, until = account_window(now, days)
    selection = select_account_metrics(requested, breakdown=breakdown, version=version)
    values: list[AccountInsightValue] = []
    if selection.send:
        params: dict[str, str | int] = {
            "metric": ",".join(selection.send),
            "period": "day",
            "metric_type": "total_value",
            "since": since,
            "until": until,
        }
        if breakdown is not None:
            params["breakdown"] = breakdown
        response = await reader.get(ig_user_id, "insights", params=params, account_key=ig_user_id)
        values = parse_account_values(response.data, selection.send, breakdown=breakdown is not None)
    demo: DemographicsResult | None = None
    if demographics is not None:
        req = demographics_request(audience, demographics, timeframe)
        response = await reader.get(
            ig_user_id,
            "insights",
            params={
                "metric": req.metric,
                "period": req.period,
                "metric_type": req.metric_type,
                "breakdown": req.breakdown,
                "timeframe": req.timeframe,
            },
            account_key=ig_user_id,
        )
        rows: list[BreakdownRow] = []
        data = response.data.get("data")
        if isinstance(data, list) and data and isinstance(data[0], Mapping):
            rows = _rows(_total(data[0]), MAX_DEMOGRAPHIC_ROWS)
        demo = DemographicsResult(
            metric=req.metric,
            breakdown=req.breakdown,
            timeframe=req.timeframe,
            status="ok" if rows else "no_data_yet",
            rows=rows,
        )
    return AccountInsights(
        ig_user_id=ig_user_id,
        since=_utc(since),
        until=_utc(until),
        allowlist_version=selection.table_version,
        graph_version=version,
        newer_than_allowlist=selection.newer_than_allowlist,
        values=values,
        refused=[
            RefusedMetric(name=r.name, reason=r.reason, replacement=r.replacement) for r in selection.refused
        ],
        demographics=demo,
    )

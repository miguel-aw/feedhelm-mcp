"""Usage header parsing: percentages, regain minutes, and tolerance of bad input."""

import httpx
import pytest

from feedhelm_mcp.graph.usage import (
    APP_USAGE_HEADER,
    BUC_USAGE_HEADER,
    UsageSnapshot,
    parse_usage,
)
from tests.fakes.graph_fixtures import usage_headers


def test_header_constants_are_lowercase() -> None:
    assert APP_USAGE_HEADER == "x-app-usage"
    assert BUC_USAGE_HEADER == "x-business-use-case-usage"


def test_app_usage_parses() -> None:
    snap = parse_usage(usage_headers(app={"call_count": 28, "total_time": 25, "total_cputime": 40}))
    assert snap is not None
    assert snap.app_call_pct == 28
    assert snap.app_time_pct == 25
    assert snap.app_cputime_pct == 40
    assert snap.max_pct == 40
    assert snap.buc_max_pct is None
    assert snap.regain_access_minutes is None


def test_buc_usage_takes_max_across_businesses() -> None:
    buc = {
        "1111": [
            {
                "type": "instagram",
                "call_count": 5,
                "total_cputime": 1,
                "total_time": 2,
                "estimated_time_to_regain_access": 0,
            },
        ],
        "2222": [
            {
                "type": "instagram",
                "call_count": 3,
                "total_cputime": 77,
                "total_time": 9,
                "estimated_time_to_regain_access": 4,
            },
            {
                "type": "instagram",
                "call_count": 12,
                "total_cputime": 1,
                "total_time": 90,
                "estimated_time_to_regain_access": 11,
            },
        ],
    }
    snap = parse_usage(usage_headers(buc=buc))
    assert snap is not None
    assert snap.buc_max_pct == 90
    assert snap.regain_access_minutes == 11
    assert snap.max_pct == 90


def test_regain_zero_means_none() -> None:
    buc = {
        "1": [{"call_count": 1, "total_cputime": 1, "total_time": 1, "estimated_time_to_regain_access": 0}]
    }
    snap = parse_usage(usage_headers(buc=buc))
    assert snap is not None
    assert snap.regain_access_minutes is None


def test_header_names_case_insensitive_for_httpx_and_dict() -> None:
    raw = usage_headers(app={"call_count": 7})
    from_httpx = parse_usage(httpx.Headers(raw))
    from_lower = parse_usage({k.lower(): v for k, v in raw.items()})
    from_upper = parse_usage({k.upper(): v for k, v in raw.items()})
    expected = UsageSnapshot(7, None, None, None, None)
    assert from_httpx == expected
    assert from_lower == expected
    assert from_upper == expected


def test_no_headers_returns_none() -> None:
    assert parse_usage({}) is None
    assert parse_usage({"content-type": "application/json"}) is None


@pytest.mark.parametrize(
    "value",
    [
        "not json at all",
        "[1, 2, 3]",
        '"a string"',
        '{"call_count": "28"}',
        '{"call_count": true, "total_time": false}',
        '{"call_count": null}',
        "",
    ],
)
def test_malformed_app_header_is_ignored(value: str) -> None:
    assert parse_usage({"X-App-Usage": value}) is None


@pytest.mark.parametrize(
    "value",
    [
        "{bad",
        "[]",
        '{"1": "oops"}',
        '{"1": [1, 2]}',
        '{"1": [{"call_count": "x"}]}',
        '{"1": [{"call_count": true}]}',
    ],
)
def test_malformed_buc_header_is_ignored(value: str) -> None:
    assert parse_usage({"X-Business-Use-Case-Usage": value}) is None


def test_bad_header_does_not_hide_good_one() -> None:
    headers = {"X-App-Usage": "garbage", **usage_headers(app=None, buc={"1": [{"call_count": 50}]})}
    snap = parse_usage(headers)
    assert snap is not None
    assert snap.buc_max_pct == 50


def test_floats_round_down() -> None:
    snap = parse_usage(usage_headers(app={"call_count": 28.9, "total_time": 3.2}))
    assert snap is not None
    assert snap.app_call_pct == 28
    assert snap.app_time_pct == 3

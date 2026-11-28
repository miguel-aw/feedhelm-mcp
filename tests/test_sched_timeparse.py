"""Pure time parser (Phase 8): explicit offset or configured zone, UTC out, plain problem keys."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from feedhelm_mcp.scheduling.timeparse import (
    LocalParts,
    ParsedWhen,
    local_parts,
    parse_when,
    zone_from_localtime_target,
)

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def parse(text: str, zone: ZoneInfo | None = None, now: datetime = NOW) -> ParsedWhen | str:
    return parse_when(text, zone=zone, now=now, min_lead_s=120, max_days=60)


def test_offset_gives_utc() -> None:
    assert parse("2026-11-21T09:00-05:00") == ParsedWhen(datetime(2026, 11, 21, 14, 0, tzinfo=UTC), False)


@pytest.mark.parametrize("text", ["2026-11-21T14:00Z", "2026-11-21 14:00Z", "2026-11-21T14:00:00+00:00"])
def test_z_space_and_seconds_forms(text: str) -> None:
    assert parse(text) == ParsedWhen(datetime(2026, 11, 21, 14, 0, tzinfo=UTC), False)


def test_no_offset_without_zone_asks_for_zone() -> None:
    assert parse("2026-11-21T09:00") == "sched.timezone_needed"


def test_no_offset_uses_configured_zone() -> None:
    assert parse("2026-11-21T09:00", NY) == ParsedWhen(datetime(2026, 11, 21, 14, 0, tzinfo=UTC), False)


def test_offset_wins_over_zone() -> None:
    assert parse("2026-11-21T09:00-03:00", NY) == ParsedWhen(datetime(2026, 11, 21, 12, 0, tzinfo=UTC), False)


def test_dst_gap_is_refused() -> None:
    now = datetime(2026, 3, 1, tzinfo=UTC)
    assert parse("2026-03-08T02:30", NY, now) == "sched.time_does_not_exist"


def test_dst_overlap_uses_first_occurrence_and_flags_it() -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    got = parse("2026-11-01T01:30", NY, now)
    assert got == ParsedWhen(datetime(2026, 11, 1, 5, 30, tzinfo=UTC), True)


@pytest.mark.parametrize(
    "text",
    [
        "garbage",
        "2026-11-21",
        "2026-11-21T09",
        "2026-13-21T09:00Z",
        "2026-11-21T09:00+99:00",
        "",
        "x2026-11-21T09:00Z",
    ],
)
def test_bad_format(text: str) -> None:
    assert parse(text, NY) == "sched.time_bad_format"


def test_bounds_inclusive_at_edges() -> None:
    soonest = NOW + timedelta(seconds=120)
    farthest = NOW + timedelta(days=60)
    assert isinstance(parse(soonest.strftime("%Y-%m-%dT%H:%M:%SZ")), ParsedWhen)
    assert isinstance(parse(farthest.strftime("%Y-%m-%dT%H:%M:%SZ")), ParsedWhen)
    assert parse((soonest - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")) == "sched.time_too_soon"
    assert parse((farthest + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")) == "sched.time_too_far"


def test_local_parts_pads_and_counts_weekday_from_monday() -> None:
    lisbon = ZoneInfo("Europe/Lisbon")
    got = local_parts(datetime(2026, 11, 21, 9, 5, tzinfo=UTC), lisbon)
    assert got == LocalParts(
        weekday=5, day=21, month=11, year=2026, hour="09", minute="05", zone="Europe/Lisbon"
    )


def test_zone_from_localtime_target() -> None:
    assert zone_from_localtime_target("/var/db/timezone/zoneinfo/Europe/Lisbon") == "Europe/Lisbon"
    assert zone_from_localtime_target("/usr/share/zoneinfo.default/America/Sao_Paulo") is None
    assert zone_from_localtime_target("/etc/localtime") is None
    assert zone_from_localtime_target("/var/db/timezone/zoneinfo/Mars/Base") is None

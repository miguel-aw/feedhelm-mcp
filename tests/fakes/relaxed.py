"""Write limits loose enough for tests that make many writes in a row.

The shipped defaults are human-paced (minutes apart, a handful per hour), which is right for a real
account and wrong for a test that fires several writes inside one second. Tests that are not about
pacing spread this into their Settings; tests about pacing set their own values.
"""

from typing import Any, Final

RELAXED: Final[dict[str, Any]] = {
    "write_min_interval_seconds": 0,
    "write_cap_per_hour": 30,
    "write_cap_per_day": 100,
    "write_burst_max": 50,
    "write_burst_window_seconds": 60,
}

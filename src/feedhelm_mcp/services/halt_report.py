"""Reading the shared halt for the places that only show it: doctor, verify and server_status.

The wording lives in tools/halt_notice.py (core layers carry message keys, never text).

Opens the local database only when it already exists (a read never creates state) and makes no
Graph call."""

from pathlib import Path

from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling import meta_halt
from feedhelm_mcp.scheduling.meta_halt import HaltInfo
from feedhelm_mcp.scheduling.store import ScheduleStore


def read_halt(state_dir: Path, clock: WallClock) -> HaltInfo | None:
    path = state_dir / SAFETY_DB_NAME
    if not path.exists():
        return None
    db = open_db(path)
    try:
        return meta_halt.active(ScheduleStore(db, clock))
    finally:
        db.close()

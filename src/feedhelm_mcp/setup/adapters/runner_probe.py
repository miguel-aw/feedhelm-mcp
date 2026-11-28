"""Read-only picture of the scheduled-post helper on this computer.

Install facts come from the launchd installer (files and exit codes only); the rest comes from the queue
database when it exists. Nothing here changes anything. It is blocking (a short `launchctl` call and a
database read), so async callers run it on a worker thread, and it opens its own database connection.
"""

from pathlib import Path

from feedhelm_mcp.safety.clock import WallClock
from feedhelm_mcp.safety.store import SAFETY_DB_NAME, open_db
from feedhelm_mcp.scheduling.runner_view import DARWIN, build_runner_status
from feedhelm_mcp.scheduling.status import RunnerStatus
from feedhelm_mcp.scheduling.store import ScheduleStore
from feedhelm_mcp.setup.adapters.command_runner import SubprocessRunner
from feedhelm_mcp.setup.adapters.environment import RealEnvironment
from feedhelm_mcp.setup.adapters.fs import RealFs
from feedhelm_mcp.setup.adapters.launchd import LaunchdInstaller


def probe_runner_status(state: Path, clock: WallClock, platform: str) -> RunnerStatus:
    installed, loaded, program = False, None, False
    if platform == DARWIN:
        probe = LaunchdInstaller(RealFs(clock), SubprocessRunner(), RealEnvironment(), state).status()
        installed, loaded, program = probe.installed, probe.loaded, probe.program_exists
    path = state / SAFETY_DB_NAME
    if not path.exists():
        return build_runner_status(
            platform=platform, installed=installed, loaded=loaded, program_exists=program, store=None
        )
    db = open_db(path)
    try:
        return build_runner_status(
            platform=platform,
            installed=installed,
            loaded=loaded,
            program_exists=program,
            store=ScheduleStore(db, clock),
        )
    finally:
        db.close()

"""Production wiring of the schedule tools: nothing opens or runs until a tool needs it."""

from pathlib import Path

import pytest

from feedhelm_mcp.compose import build_schedule_deps
from feedhelm_mcp.safety.store import SAFETY_DB_NAME
from feedhelm_mcp.scheduling.model import RunnerKey
from feedhelm_mcp.setup.adapters import runner_probe
from feedhelm_mcp.setup.core.runner_hook import InstallProbe
from tests.fakes.schedule_rig import schedule_rig


async def test_building_the_deps_opens_nothing_and_other_systems_have_no_helper(
    tmp_path: Path, canary: str
) -> None:
    async with schedule_rig(tmp_path, canary) as rig:
        db = rig.state_dir / SAFETY_DB_NAME
        db.unlink(missing_ok=True)
        deps = build_schedule_deps(rig.stack, platform="linux")
        assert not db.exists()
        status = deps.runner_status()
        assert status.platform_supported is False and status.installed is False
        assert deps.state_dir == rig.state_dir


async def test_the_status_joins_the_installer_probe_with_the_queue(
    tmp_path: Path, canary: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Probe:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def status(self) -> InstallProbe:
            return InstallProbe(installed=True, loaded=True, program_exists=True)

    monkeypatch.setattr(runner_probe, "LaunchdInstaller", Probe)
    async with schedule_rig(tmp_path, canary) as rig:
        rig.store.runner_set(RunnerKey.LAST_TICK_AT, "123.0")
        status = build_schedule_deps(rig.stack, platform="darwin").runner_status()
        assert (status.platform_supported, status.installed, status.loaded) == (True, True, True)
        assert status.last_tick_at == 123.0 and status.halted_reason is None


async def test_the_store_is_shared_between_calls(tmp_path: Path, canary: str) -> None:
    async with schedule_rig(tmp_path, canary) as rig:
        deps = build_schedule_deps(rig.stack, platform="linux")
        assert deps.store() is deps.store()
        assert deps.taint_probe() is False

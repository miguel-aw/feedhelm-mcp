"""The macOS installer for the scheduled-post helper, behind the `RunnerInstaller` Protocol.

It touches the machine only through the `Fs` and `CommandRunner` ports, so every step is testable with
fakes. `launchctl print` output is not an API: only exit codes are read. Install always runs bootout
(ignored when not loaded), enable (clears an older disable) and bootstrap, and a failed bootstrap removes
the plist again so nothing is left half-installed. Uninstall removes the plist and the runner folder
only; the audit log, the publish history and the queue database stay.
"""

import plistlib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from feedhelm_mcp.scheduling.model import RUNNER_DIR
from feedhelm_mcp.setup.core.launchd_plist import LABEL, plist_path, render_plist
from feedhelm_mcp.setup.core.ports import CommandRunner, Environment, Fs
from feedhelm_mcp.setup.core.runner_hook import InstallOutcome, InstallProbe, RunnerPlan

LAUNCHCTL: Final = "/bin/launchctl"
NOT_FOUND_CODE: Final = 127


class LaunchdInstaller:
    name = "launchd"
    platforms: tuple[str, ...] = ("darwin",)

    def __init__(
        self,
        fs: Fs,
        runner: CommandRunner,
        env: Environment,
        state_dir: Path,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._fs = fs
        self._runner = runner
        self._env = env
        self._state_dir = state_dir
        self._environ = dict(environ) if environ is not None else {"HOME": str(env.home)}

    def available(self, env: Environment) -> bool:
        return env.platform == "darwin" and env.uid is not None

    def _domain(self) -> str:
        return f"gui/{self._env.uid}"

    def _service(self) -> str:
        return f"{self._domain()}/{LABEL}"

    def _plist(self) -> Path:
        return plist_path(self._env.home)

    def _launchctl(self, *args: str) -> int:
        return self._runner.run([LAUNCHCTL, *args]).returncode

    def _loaded(self) -> bool | None:
        code = self._launchctl("print", self._service())
        return None if code == NOT_FOUND_CODE else code == 0

    def install(self, plan: RunnerPlan, *, dry_run: bool) -> InstallOutcome:
        try:
            data = render_plist(plan, self._environ)
        except ValueError:
            return InstallOutcome.FAILED
        target = self._plist()
        if self._fs.exists(target) and self._fs.read_bytes(target) == data and self._loaded() is True:
            return InstallOutcome.ALREADY_INSTALLED
        if dry_run:
            return InstallOutcome.INSTALLED
        try:
            if not self._fs.exists(plan.log_path):
                self._fs.write_atomic(plan.log_path, b"", backup=False)
            self._fs.write_atomic(target, data, backup=False)
        except OSError:
            return InstallOutcome.FAILED
        self._launchctl("bootout", self._service())
        self._launchctl("enable", self._service())
        if self._launchctl("bootstrap", self._domain(), str(target)) != 0:
            self._remove_plist()
            return InstallOutcome.FAILED
        return InstallOutcome.INSTALLED

    def _remove_plist(self) -> bool:
        try:
            self._fs.remove(self._plist())
        except OSError:
            return False
        return True

    def uninstall(self) -> InstallOutcome:
        self._launchctl("bootout", self._service())
        try:
            self._fs.remove(self._plist())
            self._fs.remove_tree(self._state_dir / RUNNER_DIR, inside=self._state_dir)
        except OSError:
            return InstallOutcome.FAILED
        return InstallOutcome.INSTALLED

    def _program_of_plist(self) -> str | None:
        try:
            arguments = plistlib.loads(self._fs.read_bytes(self._plist())).get("ProgramArguments")
        except (OSError, ValueError, plistlib.InvalidFileException, AttributeError):
            return None
        if isinstance(arguments, list) and arguments and isinstance(arguments[0], str):
            return arguments[0]
        return None

    def status(self) -> InstallProbe:
        installed = self._fs.exists(self._plist())
        if not installed:
            return InstallProbe(installed=False, loaded=False, program_exists=False)
        program = self._program_of_plist()
        return InstallProbe(
            installed=True,
            loaded=self._loaded(),
            program_exists=program is not None and self._fs.exists(Path(program)),
        )

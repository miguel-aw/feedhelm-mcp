"""The real machine as the setup flow sees it: platform, home, terminal, interpreter, PATH lookup."""

import os
import shutil
import sys
from pathlib import Path
from typing import Final

LOCALTIME_LINK: Final = "/etc/localtime"
"""Where the system keeps its time zone link; read at call time so tests can point elsewhere."""


class RealEnvironment:
    @property
    def platform(self) -> str:
        return sys.platform

    @property
    def home(self) -> Path:
        return Path.home()

    @property
    def is_tty(self) -> bool:
        return sys.stdin.isatty()

    @property
    def executable(self) -> str:
        return sys.executable

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    @property
    def uid(self) -> int | None:
        return None if sys.platform == "win32" else os.getuid()

    @property
    def localtime_target(self) -> str | None:
        if not os.path.lexists(LOCALTIME_LINK):
            return None
        return os.path.realpath(LOCALTIME_LINK)

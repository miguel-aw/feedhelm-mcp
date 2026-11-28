"""Pure builders for the `instagram` entry written into client configs.

Rules: the command is always an ABSOLUTE path (GUI apps such as Claude Desktop do not
inherit the shell PATH), and an entry never has an `env` block (the server reads its
credentials itself; nothing secret ever goes into a client config).

The `uvx --from feedhelm-mcp` form cannot be tested live until the owner publishes
the package (flip PACKAGE_PUBLISHED then). Until then the python-module form is
the fallback. Executable order: (1) an installed `feedhelm`; (2) uvx, only once the
package is published; (3) the python module of the running interpreter.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Final, Literal

PACKAGE_PUBLISHED: Final[bool] = False

DISTRIBUTION: Final = "feedhelm-mcp"
COMMAND: Final = "feedhelm"
# uvx runs the server in an isolated environment that has no `keyring`; without it the token saved
# in the system keychain is invisible. Every uvx form therefore adds it explicitly.
UVX_WITH_KEYRING: Final = ("--with", "keyring")

type ExecutableKind = Literal["installed", "uvx", "python_module"]


@dataclass(frozen=True)
class ExecutableChoice:
    kind: ExecutableKind
    path: str


def is_absolute(path: str, platform: str) -> bool:
    if not path:
        return False
    if platform == "win32":
        return PureWindowsPath(path).is_absolute()
    return PurePosixPath(path).is_absolute()


def _require_absolute(path: str, platform: str) -> str:
    if not is_absolute(path, platform):
        raise ValueError("the program path must be absolute")
    return path


def build_server_entry(executable: str, *, via_uvx: bool, platform: str = "linux") -> dict[str, Any]:
    _require_absolute(executable, platform)
    if via_uvx:
        return {"command": executable, "args": [*UVX_WITH_KEYRING, "--from", DISTRIBUTION, COMMAND, "serve"]}
    return {"command": executable, "args": ["serve"]}


def build_python_module_entry(python: str, *, platform: str = "linux") -> dict[str, Any]:
    _require_absolute(python, platform)
    return {"command": python, "args": ["-m", "feedhelm_mcp", "serve"]}


def choose_executable(env_which: Callable[[str], str | None], python: str, platform: str) -> ExecutableChoice:
    _require_absolute(python, platform)
    installed = env_which(COMMAND)
    if installed and is_absolute(installed, platform):
        return ExecutableChoice("installed", installed)
    if PACKAGE_PUBLISHED:
        uvx = env_which("uvx")
        if uvx and is_absolute(uvx, platform):
            return ExecutableChoice("uvx", uvx)
    return ExecutableChoice("python_module", python)


def entry_for(choice: ExecutableChoice, platform: str = "linux") -> dict[str, Any]:
    if choice.kind == "python_module":
        return build_python_module_entry(choice.path, platform=platform)
    return build_server_entry(choice.path, via_uvx=choice.kind == "uvx", platform=platform)


def runner_program(choice: ExecutableChoice, platform: str = "linux") -> tuple[str, ...]:
    """The command line of one runner pass, from the same executable choice as the server entry.

    An installed `feedhelm` is preferred. The uvx form resolves the package on every run, so it is
    only chosen once the package is published (see PACKAGE_PUBLISHED); the python-module form depends
    on the interpreter path staying valid. Every path must be absolute: the OS has no shell PATH.
    """
    _require_absolute(choice.path, platform)
    if choice.kind == "python_module":
        return (choice.path, "-m", "feedhelm_mcp", "runner", "tick")
    if choice.kind == "uvx":
        return (choice.path, *UVX_WITH_KEYRING, "--from", DISTRIBUTION, COMMAND, "runner", "tick")
    return (choice.path, "runner", "tick")

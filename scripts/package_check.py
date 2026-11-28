"""Packaging smoke check: build a wheel, inspect it, install it two ways, handshake over stdio.

Dev-only (not packaged). Stdlib only; every subprocess uses an argument list. Needs `uv`/`uvx` on
PATH and the uv cache or network to fetch dependencies. Nothing is published and no real
credential or Meta host is involved. Exit 0 when every step passes, 1 on the first failure.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_PARTS = ("tests/", ".planning/", ".env", "BRIEF.md", ".denylist", "CLAUDE.md", ".claude/")
SDIST_TOP = frozenset(
    {
        "src",
        "tests",
        "docs",
        "scripts",
        "README.md",
        "README.pt-BR.md",
        "LICENSE",
        "CHANGELOG.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        ".env.example",
        "pyproject.toml",
        ".gitignore",
        "PKG-INFO",
    }
)
SDIST_FORBIDDEN = (".planning/", "BRIEF.md", "CLAUDE.md", ".denylist.local", ".claude/", "temp/")
SKILL_PREFIX = "feedhelm_mcp/setup/skill/feedhelm-connect/"
SKILL_SOURCE = ROOT / "src" / "feedhelm_mcp" / "setup" / "skill" / "feedhelm-connect"
ENTRY_POINT = "feedhelm = feedhelm_mcp.cli.main:main"
READ_TIMEOUT = 90.0


def expected_tools() -> frozenset[str]:
    """Names the default server registers, derived from the read registry (no network, no token)."""
    from feedhelm_mcp.config.settings import LoadedSettings, Settings
    from feedhelm_mcp.redact.redactor import Redactor
    from feedhelm_mcp.tools.registry import build_read_specs
    from feedhelm_mcp.tools.runtime import ReadRuntime

    previous = os.environ.get("XDG_STATE_HOME")
    with tempfile.TemporaryDirectory(prefix="package-check-state-") as state:
        os.environ["XDG_STATE_HOME"] = state  # the safety context only computes a path; keep it in a temp dir
        try:
            settings = Settings(_env_file=None, ig_user_id="1784000000")  # type: ignore[call-arg]
            loaded = LoadedSettings(settings, Path(state) / "config.toml", False, None, False, {})
            runtime = ReadRuntime(settings, None, Redactor(), "en", token_source=None)
            return frozenset(spec.name for spec in build_read_specs(runtime, loaded, "0.0.0"))
        finally:
            if previous is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = previous


class CheckError(Exception):
    pass


def ok(step: str, detail: str = "") -> None:
    print(f"PASS {step}" + (f": {detail}" if detail else ""))


def fail(step: str, detail: str) -> CheckError:
    print(f"FAIL {step}: {detail}")
    return CheckError(step)


def run(
    argv: list[str], env: dict[str, str] | None = None, timeout: float = 600.0
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, env=env, timeout=timeout, check=False)


def uv_cache_dir() -> str:
    result = run(["uv", "cache", "dir"])
    return result.stdout.strip() if result.returncode == 0 else ""


def isolated_env(home: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "cfg"),
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
    }
    cache = uv_cache_dir()
    if cache:
        env["UV_CACHE_DIR"] = cache  # the real cache, so a temporary HOME does not force a cold download
    return env


def build_wheel(out: Path) -> Path:
    result = run(["uv", "build", "--wheel", "--out-dir", str(out)])
    if result.returncode != 0:
        raise fail("build", result.stderr.strip()[-400:])
    wheels = sorted(out.glob("*.whl"))
    if len(wheels) != 1:
        raise fail("build", f"expected one wheel, found {len(wheels)}")
    ok("build", wheels[0].name)
    return wheels[0]


def build_sdist(out: Path) -> Path:
    result = run(["uv", "build", "--sdist", "--out-dir", str(out)])
    if result.returncode != 0:
        raise fail("build sdist", result.stderr.strip()[-400:])
    sdists = sorted(out.glob("*.tar.gz"))
    if len(sdists) != 1:
        raise fail("build sdist", f"expected one sdist, found {len(sdists)}")
    ok("build sdist", sdists[0].name)
    return sdists[0]


def sdist_problems(names: list[str]) -> list[str]:
    """Pure: members of an sdist that are outside the allowlist or on the forbidden list."""
    root = names[0].split("/")[0] if names else ""
    problems: list[str] = []
    for name in names:
        rel = name.removeprefix(root).lstrip("/")
        if not rel:
            continue
        if rel.split("/")[0] not in SDIST_TOP:
            problems.append(f"unexpected member: {rel}")
        if any(part in rel for part in SDIST_FORBIDDEN):
            problems.append(f"forbidden member: {rel}")
    return problems


def inspect_sdist(path: Path) -> None:
    with tarfile.open(path, "r:gz") as archive:
        names = archive.getnames()
    problems = sdist_problems(names)
    if problems:
        raise fail("sdist contents", problems[0])
    ok("sdist contents", f"{len(names)} members")


def missing_skill_members(names: list[str]) -> list[str]:
    """Skill files present in the source tree but absent from the wheel member names."""
    expected = sorted(
        SKILL_PREFIX + p.relative_to(SKILL_SOURCE).as_posix() for p in SKILL_SOURCE.rglob("*") if p.is_file()
    )
    present = set(names)
    return [member for member in expected if member not in present]


def inspect_wheel(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        dist_info = {n.split("/")[0] for n in names if n.split("/")[0].endswith(".dist-info")}
        if len(dist_info) != 1:
            raise fail("contents", "expected exactly one dist-info directory")
        info = next(iter(dist_info))
        for name in names:
            top = name.split("/")[0]
            if top not in ("feedhelm_mcp", info):
                raise fail("contents", f"unexpected top-level member: {name}")
            if any(part in name for part in FORBIDDEN_PARTS):
                raise fail("contents", f"forbidden member: {name}")
        if "feedhelm_mcp/py.typed" not in names:
            raise fail("contents", "py.typed is missing")
        absent = missing_skill_members(names)
        if absent:
            raise fail("contents", f"the packaged skill is incomplete, missing: {absent[0]}")
        ok("contents", f"{len(names)} members, only feedhelm_mcp and {info}")
        entry = archive.read(f"{info}/entry_points.txt").decode()
        if ENTRY_POINT not in entry:
            raise fail("metadata", "entry point feedhelm is missing")
        metadata = archive.read(f"{info}/METADATA").decode()
    for extra in ("keyring", "s3"):
        if f"Provides-Extra: {extra}" not in metadata:
            raise fail("metadata", f"extra {extra} is not declared")
    for line in metadata.splitlines():
        if (
            line.startswith("Requires-Dist: boto3")
            and 'extra == "s3"' not in line
            and "extra == 's3'" not in line
        ):
            raise fail("metadata", "boto3 is not limited to the s3 extra")
    ok("metadata", "entry point, extras keyring and s3, boto3 only under s3")


def installed_version(wheel: Path, env: dict[str, str]) -> None:
    base = ["uvx", "--isolated", "--from", str(wheel), "feedhelm", "version"]
    result = run([base[0], "--offline", *base[1:]], env=env)
    note = ""
    if result.returncode != 0:
        result = run(base, env=env)
        note = " (retried with the network)"
    if result.returncode != 0 or not re.search(r"feedhelm \d+\.\d+", result.stdout):
        raise fail("version", (result.stderr or result.stdout).strip()[-400:])
    ok("version", result.stdout.strip() + note)


def setup_help_problem(returncode: int, stdout: str) -> str | None:
    """None when `feedhelm setup --help` worked (exit 0 and the help names the command)."""
    if returncode != 0:
        return f"exit code {returncode}"
    if "setup" not in stdout or "--dry-run" not in stdout:
        return "the help text does not describe the setup command"
    return None


def installed_setup_help(wheel: Path, env: dict[str, str]) -> None:
    """The wizard's help runs from the installed wheel (prints help only; nothing is configured)."""
    base = ["uvx", "--isolated", "--from", str(wheel), "feedhelm", "setup", "--help"]
    result = run([base[0], "--offline", *base[1:]], env=env)
    if result.returncode != 0:
        result = run(base, env=env)
    problem = setup_help_problem(result.returncode, result.stdout)
    if problem is not None:
        raise fail("setup help", f"{problem}: {(result.stderr or result.stdout).strip()[-300:]}")
    ok("setup help", "feedhelm setup --help exits 0 from the installed wheel")


def _reader(stream: object, lines: queue.Queue[str | None]) -> None:
    for raw in iter(stream.readline, ""):  # type: ignore[attr-defined]
        lines.put(raw)
    lines.put(None)


def handshake(argv: list[str], env: dict[str, str], cwd: Path, step: str) -> None:
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=cwd,
    )
    if proc.stdin is None or proc.stdout is None or proc.stderr is None:
        raise fail(step, "pipes were not created")
    lines: queue.Queue[str | None] = queue.Queue()
    threading.Thread(target=_reader, args=(proc.stdout, lines), daemon=True).start()
    threading.Thread(target=lambda: proc.stderr.read(), daemon=True).start()

    def send(message: dict[str, object]) -> None:
        proc.stdin.write(json.dumps(message) + "\n")  # type: ignore[union-attr]
        proc.stdin.flush()  # type: ignore[union-attr]

    def receive(request_id: int) -> dict[str, object]:
        while True:
            try:
                line = lines.get(timeout=READ_TIMEOUT)
            except queue.Empty:
                raise fail(step, f"no response to request {request_id} in {READ_TIMEOUT:.0f}s") from None
            if line is None:
                raise fail(step, "server closed stdout early")
            try:
                data = json.loads(line)
            except ValueError:
                raise fail(step, "stdout carried a line that is not JSON") from None
            if isinstance(data, dict) and data.get("id") == request_id:
                return data

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "package-check", "version": "0"},
                },
            }
        )
        init = receive(1)
        server = init.get("result", {}).get("serverInfo", {})  # type: ignore[union-attr]
        if server.get("name") != "feedhelm":
            raise fail(step, f"unexpected server name {server.get('name')!r}")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = {t["name"]: t for t in receive(2)["result"]["tools"]}  # type: ignore[index]
        expected = expected_tools()
        if set(tools) != expected:
            raise fail(step, f"tool set differs: {sorted(set(tools) ^ expected)}")
        for name, tool in tools.items():
            if tool.get("annotations", {}).get("readOnlyHint") is not True:
                raise fail(step, f"{name} is not read-only")
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    ok(step, f"server feedhelm, {len(expected)} read-only tools")


def pip_install(wheel: Path, tmp: Path, env: dict[str, str]) -> None:
    venv = tmp / "venv"
    for argv in (
        ["uv", "venv", str(venv)],
        ["uv", "pip", "install", "--python", str(venv), f"{wheel}[keyring]"],
    ):
        result = run(argv, env=env)
        if result.returncode != 0:
            raise fail("pip install", result.stderr.strip()[-400:])
    command = venv / ("Scripts" if os.name == "nt" else "bin") / "feedhelm"
    result = run([str(command), "version"], env=env)
    if result.returncode != 0 or "feedhelm" not in result.stdout:
        raise fail("pip install", (result.stderr or result.stdout).strip()[-400:])
    ok(
        "pip install",
        f"{result.stdout.strip()} with the keyring extra (the s3 extra is not installed here: "
        "it would pull boto3 from the network)",
    )


def main() -> int:
    os.chdir(ROOT)
    try:
        with tempfile.TemporaryDirectory(prefix="package-check-") as raw:
            tmp = Path(raw)
            home = tmp / "home"
            home.mkdir()
            env = isolated_env(home)
            wheel = build_wheel(tmp / "dist")
            inspect_wheel(wheel)
            inspect_sdist(build_sdist(tmp / "dist-sdist"))
            installed_version(wheel, env)
            installed_setup_help(wheel, env)
            handshake(
                ["uvx", "--isolated", "--with", "keyring", "--from", str(wheel), "feedhelm"],
                env,
                tmp,
                "stdio handshake",
            )
            pip_install(wheel, tmp, env)
    except CheckError:
        return 1
    print("package-check: all steps passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

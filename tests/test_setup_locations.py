"""Client config locations are pure functions of platform, home and appdata."""

from pathlib import Path, PureWindowsPath

from feedhelm_mcp.setup.core.locations import claude_skills_dir, desktop_app_dir, desktop_config_path

HOME = Path("/fake-home")


def test_macos() -> None:
    path = desktop_config_path("darwin", HOME, None)
    assert path == HOME / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    assert desktop_app_dir("darwin", HOME, None) == path.parent


def test_windows_uses_appdata() -> None:
    appdata = PureWindowsPath("C:/AppData/Roaming")
    path = desktop_config_path("win32", HOME, appdata)
    assert path == appdata / "Claude" / "claude_desktop_config.json"
    assert desktop_app_dir("win32", HOME, appdata) == appdata / "Claude"


def test_windows_without_appdata_is_unknown() -> None:
    assert desktop_config_path("win32", HOME, None) is None
    assert desktop_app_dir("win32", HOME, None) is None


def test_linux() -> None:
    path = desktop_config_path("linux", HOME, None)
    assert path == HOME / ".config" / "Claude" / "claude_desktop_config.json"


def test_unknown_platform_is_none() -> None:
    assert desktop_config_path("plan9", HOME, None) is None
    assert desktop_app_dir("plan9", HOME, None) is None


def test_skills_dir() -> None:
    assert claude_skills_dir(HOME) == HOME / ".claude" / "skills"

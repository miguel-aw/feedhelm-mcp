"""Where client configuration lives. Pure: platform, home and appdata are arguments.

Claude Desktop paths come from the MCP quickstart (the Linux path is unverified: the app
is not offered there). The personal skills directory is an assumption to confirm live
in the human gate of this phase.
"""

from pathlib import PurePath

CONFIG_NAME = "claude_desktop_config.json"


def desktop_app_dir(platform: str, home: PurePath, appdata: PurePath | None) -> PurePath | None:
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Claude"
    if platform == "win32":
        return appdata / "Claude" if appdata is not None else None
    if platform.startswith("linux"):
        return home / ".config" / "Claude"
    return None


def desktop_config_path(platform: str, home: PurePath, appdata: PurePath | None) -> PurePath | None:
    folder = desktop_app_dir(platform, home, appdata)
    return folder / CONFIG_NAME if folder is not None else None


def claude_skills_dir(home: PurePath) -> PurePath:
    return home / ".claude" / "skills"

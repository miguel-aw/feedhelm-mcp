"""`.env.example` documents every setting and secret variable, with empty values only."""

import re
from pathlib import Path

from feedhelm_mcp.config.settings import ENV_PREFIX, Settings
from feedhelm_mcp.credentials.provider import SECRET_ENV_VARS

ROOT = Path(__file__).resolve().parent.parent
LINE = re.compile(r"^(#\s*)?(FEEDHELM_[A-Z0-9_]+)=(.*)$")


def _entries() -> list[tuple[bool, str, str]]:
    found = []
    for raw in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        match = LINE.match(raw)
        if match:
            found.append((match.group(1) is None, match.group(2), match.group(3)))
    return found


def test_every_setting_and_secret_variable_is_documented() -> None:
    documented = {name for _, name, _ in _entries()}
    wanted = {ENV_PREFIX + field.upper() for field in Settings.model_fields}
    wanted |= set(SECRET_ENV_VARS.values())
    assert wanted - documented == set()


def test_uncommented_assignments_are_empty() -> None:
    assert [(n, v) for active, n, v in _entries() if active and v.strip()] == []


def test_secret_variables_are_listed_as_empty_active_lines() -> None:
    active = {name: value for is_active, name, value in _entries() if is_active}
    for var in SECRET_ENV_VARS.values():
        assert active.get(var) == ""


def test_template_has_english_and_portuguese_comments() -> None:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "Template only" in text and "Modelo apenas" in text
    assert "credentials set token" in text


def test_every_variable_has_a_bilingual_comment_above_it() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    for index, raw in enumerate(lines):
        match = LINE.match(raw)
        if not match or match.group(2) == "FEEDHELM_ENV_FILE":
            continue
        comment = lines[index - 1] if index else ""
        assert (comment.startswith("#") and " / " in comment) or (
            index > 1 and lines[index - 2].startswith("#") and " / " in lines[index - 2]
        ), match.group(2)

"""Rules file reader: fail closed, no symlink, size cap, cache by mtime and size (AUTO-02)."""

import os
from pathlib import Path

import pytest

from feedhelm_mcp.autoreply.model import RULES_FILE_MAX_BYTES, RuleProblem
from feedhelm_mcp.autoreply.rules import Outcome, match
from feedhelm_mcp.autoreply.rules_file import RULES_TEMPLATE_EN, RULES_TEMPLATE_PT, RulesFileReader
from feedhelm_mcp.autoreply.screens import has_link, has_mention, normalize

GOOD = 'version = 1\n\n[[rule]]\nid = "a"\nany = ["hello"]\nreplies = ["Hi there"]\n'
GOOD_SAME_SIZE = 'version = 1\n\n[[rule]]\nid = "a"\nany = ["jello"]\nreplies = ["Hi there"]\n'


def fast() -> float:
    fast.t += 0.0001  # type: ignore[attr-defined]
    return fast.t  # type: ignore[attr-defined]


fast.t = 0.0  # type: ignore[attr-defined]


def reader() -> RulesFileReader:
    return RulesFileReader(fast)


def codes(result: object) -> set[RuleProblem]:
    return {p.code for p in result.problems}  # type: ignore[attr-defined]


def test_valid_file_gives_rules_and_a_short_sha(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD, encoding="utf-8")
    result = reader().read(path)
    assert result.status == "ok"
    assert result.rules is not None
    assert len(result.rules.rules) == 1
    assert result.sha is not None
    assert len(result.sha) == 12
    int(result.sha, 16)


def test_missing_file_is_bad_file_and_no_rules(tmp_path: Path) -> None:
    result = reader().read(tmp_path / "nope.toml")
    assert result.status == "missing"
    assert result.rules is None
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_symlink_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "real.toml"
    real.write_text(GOOD, encoding="utf-8")
    link = tmp_path / "rules.toml"
    link.symlink_to(real)
    result = reader().read(link)
    assert result.rules is None
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_directory_is_refused(tmp_path: Path) -> None:
    result = reader().read(tmp_path)
    assert result.rules is None
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_oversized_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD + "# " + "x" * RULES_FILE_MAX_BYTES, encoding="utf-8")
    result = reader().read(path)
    assert result.rules is None
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_non_utf8_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_bytes(GOOD.encode() + b"# \xff\xfe\n")
    result = reader().read(path)
    assert result.rules is None
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_invalid_toml_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text("version = [\n", encoding="utf-8")
    result = reader().read(path)
    assert result.rules is None
    assert result.status == "invalid"
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_valid_toml_with_bad_rules_is_invalid_with_rule_problems(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD.replace("Hi there", "Visit https://x.example"), encoding="utf-8")
    result = reader().read(path)
    assert result.rules is None
    assert result.status == "invalid"
    assert RuleProblem.LINK_IN_TEMPLATE in codes(result)
    assert "x.example" not in repr(result.problems)


def test_unreadable_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD, encoding="utf-8")
    path.chmod(0)
    try:
        result = reader().read(path)
    finally:
        path.chmod(0o600)
    assert result.rules is None
    assert codes(result) == {RuleProblem.BAD_FILE}


def test_unchanged_mtime_and_size_use_the_cache(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD, encoding="utf-8")
    stamp = path.stat().st_mtime_ns
    r = reader()
    first = r.read(path)
    path.write_text(GOOD_SAME_SIZE, encoding="utf-8")
    os.utime(path, ns=(stamp, stamp))
    cached = r.read(path)
    assert cached.sha == first.sha
    os.utime(path, ns=(stamp + 5_000_000_000, stamp + 5_000_000_000))
    fresh = r.read(path)
    assert fresh.sha != first.sha


def test_edit_that_breaks_a_good_file_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD, encoding="utf-8")
    r = reader()
    assert r.read(path).rules is not None
    path.write_text(GOOD.replace('id = "a"', 'id = "Not Valid"'), encoding="utf-8")
    broken = r.read(path)
    assert broken.rules is None
    assert broken.status == "invalid"
    path.write_text(GOOD, encoding="utf-8")
    os.utime(path, ns=(1, 1))
    assert r.read(path).rules is not None


def test_a_file_that_becomes_a_symlink_is_refused_even_when_cached(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(GOOD, encoding="utf-8")
    r = reader()
    assert r.read(path).rules is not None
    other = tmp_path / "other.toml"
    other.write_text(GOOD, encoding="utf-8")
    path.unlink()
    path.symlink_to(other)
    assert r.read(path).rules is None


@pytest.mark.parametrize("template", [RULES_TEMPLATE_EN, RULES_TEMPLATE_PT])
def test_shipped_templates_validate_clean(tmp_path: Path, template: str) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(template, encoding="utf-8")
    result = reader().read(path)
    assert result.problems == ()
    assert result.rules is not None
    assert len(result.rules.rules) == 1
    assert len(result.rules.skips) == 1


@pytest.mark.parametrize("template", [RULES_TEMPLATE_EN, RULES_TEMPLATE_PT])
def test_shipped_templates_carry_no_link_or_mention(template: str) -> None:
    normalized = normalize(template)
    assert not has_mention(normalized)
    assert "http" not in normalized
    assert not has_link(normalized.replace("\n", " "))


def test_templates_have_the_same_structure() -> None:
    def shape(text: str) -> list[str]:
        return [ln for ln in text.splitlines() if ln and not ln.startswith("#") and "=" not in ln]

    assert shape(RULES_TEMPLATE_EN) == shape(RULES_TEMPLATE_PT)


def test_shipped_template_rule_answers_and_skip_rule_wins(tmp_path: Path) -> None:
    path = tmp_path / "rules.toml"
    path.write_text(RULES_TEMPLATE_EN, encoding="utf-8")
    rules = reader().read(path).rules
    assert rules is not None
    answered = match(rules, normalize("Thank you so much"), "1", None)
    assert answered.outcome is Outcome.MATCH
    sensitive = match(rules, normalize("thank you but I want a refund"), "2", None)
    assert sensitive.outcome is Outcome.SKIP

"""The packaged skill loads the same way from an installed package and from the source tree."""

from importlib.resources import files
from pathlib import Path

from feedhelm_mcp.setup.skill_files import SKILL_ROOT_NAME, load_skill_files, skill_file_order

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = ROOT / "src" / "feedhelm_mcp" / "setup" / "skill" / "feedhelm-connect"


def test_root_name() -> None:
    assert SKILL_ROOT_NAME == "feedhelm-connect"


def test_loads_skill_md_and_references_as_bytes() -> None:
    loaded = load_skill_files()
    assert "SKILL.md" in loaded
    assert any(name.startswith("references/") for name in loaded)
    assert all(isinstance(data, bytes) and data for data in loaded.values())


def test_keys_are_safe_relative_posix_paths() -> None:
    for name in load_skill_files():
        assert ".." not in name.split("/")
        assert "\\" not in name
        assert ".env" not in name
        assert not name.startswith("/")
        assert "__pycache__" not in name


def test_matches_source_tree_exactly() -> None:
    on_disk = {
        p.relative_to(SOURCE_DIR).as_posix(): p.read_bytes() for p in SOURCE_DIR.rglob("*") if p.is_file()
    }
    assert load_skill_files() == on_disk


def test_traversable_api_sees_the_same_root() -> None:
    root = files("feedhelm_mcp.setup") / "skill" / SKILL_ROOT_NAME
    assert root.is_dir()
    assert (root / "SKILL.md").is_file()


def test_order_puts_skill_md_first_then_references_alphabetically() -> None:
    names = ["references/z.md", "SKILL.md", "references/a.md", "other/x.md"]
    assert skill_file_order(names) == ["SKILL.md", "other/x.md", "references/a.md", "references/z.md"]
    assert skill_file_order(load_skill_files())[0] == "SKILL.md"

"""Build docs/bundle/feedhelm-connect-bundle.md from the packaged skill.

Dev-only (not packaged). `--check` exits 1 when the committed file is out of date, 0 otherwise;
without it the file is rewritten. Offline, stdlib plus this project's own loader.
"""

import argparse
import sys
from pathlib import Path

from feedhelm_mcp.setup.core.bundle import INSTALL_LINES, build_bundle
from feedhelm_mcp.setup.skill_files import load_skill_files

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "docs" / "bundle" / "feedhelm-connect-bundle.md"


def render() -> str:
    files = {name: data.decode("utf-8") for name, data in load_skill_files().items()}
    return build_bundle(files, INSTALL_LINES)


def run(output: Path, check: bool) -> int:
    text = render()
    current = output.read_text(encoding="utf-8") if output.exists() else None
    if check:
        if current == text:
            return 0
        print("bundle is out of date: run: uv run python scripts/build_bundle.py")
        return 1
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"wrote {output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 if the committed bundle is stale")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    return run(args.output, args.check)


if __name__ == "__main__":
    sys.exit(main())

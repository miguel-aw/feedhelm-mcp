.PHONY: install fmt lint typecheck test scan hooks check package-check release release-scan release-scan-args release-args release-prereqs

install:
	uv sync --all-extras --locked

fmt:
	uv run ruff format .
	uv run ruff check --fix .

lint:
	uv run ruff format --check .
	uv run ruff check .

typecheck:
	uv run mypy

test:
	uv run pytest

scan:
	uv run python scripts/denylist_scan.py .
	@if command -v gitleaks >/dev/null 2>&1; then gitleaks dir . --config .gitleaks.toml --redact --no-banner; else echo "gitleaks not installed: generic secret scan skipped (a release needs it: make release-scan)"; fi

hooks:
	git config core.hooksPath .githooks

check: lint test scan

package-check:
	uv run python scripts/package_check.py

# Release (local only: nothing here pushes, creates a repository or publishes).
# release-args and release-prereqs fail closed before any slow step runs.
release-args:
	@if [ -z "$(OUT)" ] || [ -z "$(NAME)" ] || [ -z "$(EMAIL)" ]; then echo "usage: make release OUT=<release_dir> NAME=<public name> EMAIL=<noreply email>"; exit 2; fi

release-prereqs:
	@command -v gitleaks >/dev/null 2>&1 || { echo "release gate FAILED: gitleaks is not installed. Install it (macOS: brew install gitleaks; other systems: see the gitleaks releases page) and run again. The release gate does not pass without it."; exit 1; }
	@test -f .denylist.local || { echo "release gate FAILED: .denylist.local was not found. Copy .denylist.example to .denylist.local and list your private terms; the gate does not pass without them."; exit 1; }

release: release-args release-prereqs check typecheck package-check
	uv run python scripts/build_release.py init --out "$(OUT)" --name "$(NAME)" --email "$(EMAIL)"
	$(MAKE) release-scan OUT="$(OUT)"
	cd "$(OUT)" && venv=$$(mktemp -d) && trap 'rm -rf "$$venv"' EXIT && UV_PROJECT_ENVIRONMENT="$$venv" uv run --locked python scripts/package_check.py

release-scan-args:
	@if [ -z "$(OUT)" ]; then echo "usage: make release-scan OUT=<release_dir>"; exit 2; fi

release-scan: release-scan-args release-prereqs
	@test -d "$(OUT)/.git" || { echo "release-scan FAILED: $(OUT) is not a git repository; build it first with make release."; exit 1; }
	@set -e; \
	work=$$(mktemp -d); trap 'rm -rf "$$work"' EXIT; \
	echo "== private terms: tree"; \
	uv run python scripts/denylist_scan.py --terms .denylist.local "$(OUT)"; \
	echo "== private terms: history"; \
	uv run python scripts/denylist_scan.py --terms .denylist.local --history "$(OUT)"; \
	echo "== gitleaks: tree"; \
	gitleaks dir "$(OUT)" --config .gitleaks.toml --redact --no-banner --exit-code 1 --report-path "$$work/tree.json"; \
	echo "== gitleaks: history"; \
	gitleaks git "$(OUT)" --config .gitleaks.toml --redact --no-banner --exit-code 1 --report-path "$$work/history.json"; \
	echo "== sdist: build and extract"; \
	(cd "$(OUT)" && uv build --sdist --out-dir "$$work/dist"); \
	mkdir "$$work/sdist"; \
	tar -xzf "$$work"/dist/*.tar.gz -C "$$work/sdist"; \
	echo "== private terms: sdist"; \
	uv run python scripts/denylist_scan.py --terms .denylist.local --files "$$work/sdist"; \
	echo "== gitleaks: sdist"; \
	gitleaks dir "$$work/sdist" --config .gitleaks.toml --redact --no-banner --exit-code 1 --report-path "$$work/sdist.json"; \
	echo "release-scan: all scans clean"

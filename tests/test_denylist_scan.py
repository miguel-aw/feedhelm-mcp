"""Canary tests for scripts/denylist_scan.py. Every planted secret is built at runtime."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "denylist_scan.py"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    (repo / ".gitignore").write_text(".env\n.denylist.local\n")
    return repo


def run_scan(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(repo)], capture_output=True, text=True, check=False
    )


def load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("denylist_scan", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def plant(repo: Path, text: str, name: str = "notes.txt") -> None:
    (repo / name).write_text(text + "\n")


def assert_hit(repo: Path, rule: str, secret: str) -> None:
    res = run_scan(repo)
    assert res.returncode == 1
    assert rule in res.stdout
    assert secret not in res.stdout
    assert secret not in res.stderr


def test_clean_repo_exits_zero(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    plant(repo, "nothing to see here, grace window is fine")
    assert run_scan(repo).returncode == 0


def test_meta_token_detected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret = "EA" + "A" + "x9Q" * 14
    plant(repo, f"token {secret}")
    assert_hit(repo, "meta_token", secret)


def test_local_term_detected_and_not_echoed(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    term = "zork" + "blat" + "quux"
    (repo / ".denylist.local").write_text(f"# comment\n\n{term}\n")
    plant(repo, f"hello {term.upper()} world")
    assert_hit(repo, "local_term", term)


def test_short_local_term_ignored_with_warning(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / ".denylist.local").write_text("abc\n")
    plant(repo, "abc abc abc")
    res = run_scan(repo)
    assert res.returncode == 0
    assert "short" in res.stderr.lower()


def test_bearer_token_detected_but_prose_is_not(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    plant(repo, "the Authorization: Bearer header is sent")
    assert run_scan(repo).returncode == 0
    secret = "Bear" + "er " + "k3Jx9" * 6
    plant(repo, secret, "other.txt")
    assert_hit(repo, "bearer_token", secret)


def test_token_param_detected_but_prose_is_not(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    plant(repo, "never put `access_token=` in the URL")
    assert run_scan(repo).returncode == 0
    secret = "access_" + "token=" + "Zq7Lm" * 5
    plant(repo, secret, "other.txt")
    assert_hit(repo, "token_param", secret)


def test_app_secret_pair_detected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret = "1" * 15 + "|" + "aB3dE" * 5
    plant(repo, secret)
    assert_hit(repo, "app_secret_pair", secret)


def test_aws_key_id_detected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret = "AK" + "IA" + "7" * 16
    plant(repo, secret)
    assert_hit(repo, "aws_key_id", secret)


def test_private_key_header_detected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret = "-" * 5 + "BEGIN RSA PRIV" + "ATE KEY" + "-" * 5
    plant(repo, secret)
    assert_hit(repo, "private_key", secret)


def test_home_path_real_name_detected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret = "/Us" + "ers/" + "jdoe42"
    plant(repo, f"cd {secret}/work")
    assert_hit(repo, "home_path", secret)


@pytest.mark.parametrize(
    "ok", ["/Users/<name>/x", "/Users/{user}/x", "/Users/$USER/x", "/home/runner/x", "/Users/example/x"]
)
def test_home_path_placeholders_allowed(tmp_path: Path, ok: str) -> None:
    repo = make_repo(tmp_path)
    plant(repo, ok)
    assert run_scan(repo).returncode == 0


def test_email_detected_and_allowlist(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    plant(repo, "a@example.com b@example.org 123+x@users.noreply.github.com")
    assert run_scan(repo).returncode == 0
    secret = "someone" + "@" + "realmail." + "io"
    plant(repo, secret, "other.txt")
    assert_hit(repo, "email", secret)


def test_tracked_denylist_local_fails(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / ".denylist.local").write_text("# nothing\n")
    _git(repo, "add", "-f", ".denylist.local")
    res = run_scan(repo)
    assert res.returncode == 1
    assert "denylist_tracked" in res.stdout


def test_missing_local_file_prints_notice_not_error(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    plant(repo, "clean")
    res = run_scan(repo)
    assert res.returncode == 0
    assert ".denylist.local" in res.stderr
    assert len(res.stderr.strip().splitlines()) == 1


def test_ignored_and_binary_files_skipped(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret = "EA" + "A" + "x9Q" * 14
    (repo / ".env").write_text(secret + "\n")
    (repo / "blob.bin").write_bytes(b"\x00" + secret.encode())
    assert run_scan(repo).returncode == 0


def test_scan_text_unit() -> None:
    mod = load_module()
    secret = "EA" + "A" + "x9Q" * 14
    assert mod.scan_text(f"ok\n{secret}\n", []) == [(2, "meta_token")]
    assert mod.scan_text("nothing", []) == []


def test_load_local_terms(tmp_path: Path) -> None:
    mod = load_module()
    (tmp_path / ".denylist.local").write_text("# c\n\nfake-term-one\nab\n")
    assert mod.load_local_terms(tmp_path) == ["fake-term-one"]
    assert mod.load_local_terms(tmp_path / "missing") == []


def test_list_files_excludes_ignored(tmp_path: Path) -> None:
    mod = load_module()
    repo = make_repo(tmp_path)
    plant(repo, "x")
    (repo / ".env").write_text("x")
    names = {p.name for p in mod.list_files(repo)}
    assert "notes.txt" in names
    assert ".env" not in names


def test_real_repo_tree_is_clean() -> None:
    mod = load_module()
    assert mod.main([str(REPO_ROOT)]) == 0


# --- release modes: --terms, --files, --history (09-04) -----------------------------------------

CANARY = "zork" + "blat" + "quux"
BAD_EMAIL = "someone" + "@" + "corp-test" + ".invalid"
NOREPLY = "12345+bot" + "@" + "users.noreply.github" + ".com"
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False)


def terms_file(tmp_path: Path) -> Path:
    path = tmp_path / "outside-terms.txt"
    path.write_text(f"# private\n{CANARY}\n")
    return path


def assert_no_leak(res: subprocess.CompletedProcess[str]) -> None:
    for secret in (CANARY, BAD_EMAIL, CANARY.upper()):
        assert secret not in res.stdout and secret not in res.stderr


def test_terms_file_outside_the_scanned_dir_is_applied(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    plant(repo, f"hello {CANARY} world")
    res = run_cli("--terms", str(terms_file(tmp_path)), str(repo))
    assert res.returncode == 1
    assert "notes.txt:1: local_term" in res.stdout
    assert_no_leak(res)
    assert "not found" not in res.stderr  # the missing-root-file notice is not shown with --terms


def test_terms_file_missing_exits_two_without_echoing_the_path(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    secret_dir = "hidden" + "-dir-name"
    res = run_cli("--terms", str(tmp_path / secret_dir / "x"), str(repo))
    assert res.returncode == 2
    assert secret_dir not in res.stdout + res.stderr


def test_terms_flag_without_value_is_a_usage_error() -> None:
    assert run_cli("--terms").returncode == 2


def test_files_mode_scans_a_plain_directory_including_dotfiles(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / ".hidden.txt").write_text("/Users/" + "realperson" + "/x\n")
    (root / "a.txt").write_text(f"mail {BAD_EMAIL}\n")
    (root / "bin.dat").write_bytes(b"\0\0" + BAD_EMAIL.encode())
    res = run_cli("--files", str(root))
    assert res.returncode == 1
    assert "sub/.hidden.txt:1: home_path" in res.stdout
    assert "a.txt:1: email" in res.stdout
    assert "bin.dat" not in res.stdout
    assert_no_leak(res)


def test_files_mode_clean_directory_and_symlinks_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "ok.txt").write_text("nothing here\n")
    outside = tmp_path / "outside.txt"
    outside.write_text(f"mail {BAD_EMAIL}\n")
    (root / "link.txt").symlink_to(outside)
    res = run_cli("--files", str(root))
    assert res.returncode == 0, res.stdout


def test_files_mode_with_terms(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.txt").write_text(f"x {CANARY}\n")
    res = run_cli("--files", "--terms", str(terms_file(tmp_path)), str(root))
    assert res.returncode == 1 and "a.txt:1: local_term" in res.stdout
    assert_no_leak(res)


def commit(repo: Path, message: str, *, email: str = NOREPLY, committer: str | None = None) -> str:
    env = {
        **GIT_ENV,
        "GIT_AUTHOR_NAME": "Bot",
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": "Bot",
        "GIT_COMMITTER_EMAIL": committer or email,
        "PATH": os.environ["PATH"],
    }
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, env=env)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", message], check=True, capture_output=True, env=env
    )
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return out.stdout.strip()


def history_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "hist"
    repo.mkdir()
    subprocess.run(
        ["git", "init", "-q", str(repo)],
        check=True,
        capture_output=True,
        env={**GIT_ENV, "PATH": os.environ["PATH"]},
    )
    return repo


def test_history_reports_a_term_removed_in_a_later_commit(tmp_path: Path) -> None:
    repo = history_repo(tmp_path)
    (repo / "f.txt").write_text(f"line {CANARY}\n")
    first = commit(repo, "add")
    (repo / "f.txt").write_text("clean\n")
    commit(repo, "remove")
    res = run_cli("--history", "--terms", str(terms_file(tmp_path)), str(repo))
    assert res.returncode == 1
    assert any(
        line.startswith(f"commit:{first}:") and line.endswith(": local_term")
        for line in res.stdout.splitlines()
    )
    assert_no_leak(res)


def test_history_flags_a_real_author_or_committer_email_but_not_noreply(tmp_path: Path) -> None:
    repo = history_repo(tmp_path)
    (repo / "f.txt").write_text("one\n")
    commit(repo, "ok")
    assert run_cli("--history", str(repo)).returncode == 0
    (repo / "f.txt").write_text("two\n")
    bad = commit(repo, "author", email=BAD_EMAIL)
    res = run_cli("--history", str(repo))
    assert res.returncode == 1 and f"commit:{bad}:" in res.stdout and ": email" in res.stdout
    assert_no_leak(res)
    (repo / "f.txt").write_text("three\n")
    only_committer = commit(repo, "committer", committer=BAD_EMAIL)
    res = run_cli("--history", str(repo))
    assert f"commit:{only_committer}:" in res.stdout
    assert_no_leak(res)


def test_history_ignores_the_diff_prefix_before_a_decorator(tmp_path: Path) -> None:
    repo = history_repo(tmp_path)
    lines = ["@pytest.fixture", "def a():", "    pass", "", "@pytest.mark.parametrize('x', [1])"]
    (repo / "t.py").write_text("\n".join(lines) + "\n")
    commit(repo, "decorators")
    res = run_cli("--history", str(repo))
    assert res.returncode == 0, res.stdout


def test_history_still_flags_a_real_email_inside_added_and_removed_lines(tmp_path: Path) -> None:
    repo = history_repo(tmp_path)
    (repo / "f.txt").write_text(f"contact {BAD_EMAIL}\n")
    first = commit(repo, "add")
    (repo / "f.txt").write_text("clean\n")
    commit(repo, "remove")
    res = run_cli("--history", str(repo))
    assert res.returncode == 1 and f"commit:{first}:" in res.stdout and ": email" in res.stdout
    assert_no_leak(res)


def test_history_never_prints_commit_messages(tmp_path: Path) -> None:
    repo = history_repo(tmp_path)
    (repo / "f.txt").write_text("x\n")
    commit(repo, f"message with {CANARY}")
    res = run_cli("--history", "--terms", str(terms_file(tmp_path)), str(repo))
    assert res.returncode == 1
    assert_no_leak(res)


def test_history_clean_repo_exits_zero_and_non_repo_exits_two(tmp_path: Path) -> None:
    repo = history_repo(tmp_path)
    (repo / "f.txt").write_text("clean\n")
    commit(repo, "ok")
    assert run_cli("--history", str(repo)).returncode == 0
    plain = tmp_path / "plain"
    plain.mkdir()
    assert run_cli("--history", str(plain)).returncode == 2


def test_modes_are_exclusive(tmp_path: Path) -> None:
    assert run_cli("--files", "--history", str(tmp_path)).returncode == 2

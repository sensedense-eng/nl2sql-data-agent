"""The pre-commit hook blocks a commit whose staged files contain a secret or a forbidden path.

Runs real `git commit` in a throw-away repository whose core.hooksPath points at this repo's
scripts/hooks, so the exact versioned hook and scanner are exercised.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / "scripts" / "hooks"
FAKE_KEY = "sk-" + "Zq8" * 10  # built at runtime so this file itself never matches the scanner


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "hook-test@example.invalid")
    git(tmp_path, "config", "user.name", "hook test")
    git(tmp_path, "config", "commit.gpgsign", "false")
    git(tmp_path, "config", "core.hooksPath", HOOKS.as_posix())
    return tmp_path


def commits(repo: Path) -> int:
    r = git(repo, "rev-list", "--count", "HEAD")
    return int(r.stdout) if r.returncode == 0 else 0


def test_clean_commit_passes(repo):
    (repo / "notes.txt").write_text("nothing secret here\n", encoding="utf-8")
    git(repo, "add", "notes.txt")
    r = git(repo, "commit", "-m", "clean")
    assert r.returncode == 0, r.stdout + r.stderr
    assert commits(repo) == 1


def test_staged_fake_key_is_refused(repo):
    (repo / "config.py").write_text(f'KEY = "{FAKE_KEY}"\n', encoding="utf-8")
    git(repo, "add", "config.py")
    r = git(repo, "commit", "-m", "leak")
    assert r.returncode != 0
    assert "commit refused" in r.stderr
    assert FAKE_KEY not in r.stdout + r.stderr  # the scanner masks matched values
    assert commits(repo) == 0
    assert "config.py" in git(repo, "diff", "--cached", "--name-only").stdout  # still staged, not committed


def test_staged_env_file_is_refused(repo):
    (repo / ".env").write_text("X=1\n", encoding="utf-8")
    git(repo, "add", "-f", ".env")
    r = git(repo, "commit", "-m", "env")
    assert r.returncode != 0 and commits(repo) == 0


def test_hook_is_executable_in_git():
    mode = subprocess.run(["git", "ls-files", "-s", "scripts/hooks/pre-commit"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()[0]
    assert mode == "100755"

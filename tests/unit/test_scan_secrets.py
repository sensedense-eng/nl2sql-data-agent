"""The secret scanner flags literal secrets and ignores known safe expressions."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from scan_secrets import FORBIDDEN_PATHS, PATTERNS  # noqa: E402


def hits(line: str) -> list[str]:
    return [label for label, rx in PATTERNS.items() if rx.search(line)]


@pytest.mark.parametrize("line", [
    # fake values are split with + so this file does not trip the scanner itself
    "PGPASSWORD=" + "hunter2hunter2",
    "set PGPASSWORD='" + "s3cretvalue'",
    "DEEPSEEK_API_KEY=sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2",
    "url = 'postgresql://agent_hq:" + "Zx9yW8vU7@localhost/olist'",
    "AGENT_HQ_PASSWORD=" + "Q2hhbmdlTWVQbGVhc2UxMjM0NTY",
    "-----BEGIN RSA " + "PRIVATE KEY-----",
    "ALTER ROLE x PASSWORD 'SCRAM-SHA-256$4096:" + "c2FsdHNhbHRzYWx0$abc:def'",
])
def test_flags_literal_secrets(line):
    assert hits(line), line


@pytest.mark.parametrize("line", [
    "    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)",
    "AGENT_HQ_PASSWORD=",
    "CREATE ROLE agent_hq LOGIN PASSWORD '…' NOINHERIT",
    "if not os.environ.get(\"PGPASSWORD\"):",
])
def test_ignores_safe_lines(line):
    assert not hits(line), line


@pytest.mark.parametrize("path,forbidden", [
    (".env", True), ("sub/.env", True), (".env.local", True), (".env.example", False),
    ("data/raw/olist_orders_dataset.csv", True), ("data/bird/BIRD_dev.sql", True),
    (".venv/Lib/site.py", True), ("docs/data_notes.md", False),
])
def test_forbidden_paths(path, forbidden):
    assert any(rx.search(path) for rx, _ in FORBIDDEN_PATHS) is forbidden


def _repo(tmp_path, monkeypatch, files):
    import subprocess
    for name, text in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    run = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("add", "-f", ".")
    run("-c", "user.email=test@example.invalid", "-c", "user.name=test", "commit", "-q", "-m", "t")
    monkeypatch.chdir(tmp_path)


def test_tree_mode_scans_every_committed_file(tmp_path, monkeypatch, capsys):
    from scan_secrets import main
    _repo(tmp_path, monkeypatch, {"ok.txt": "hello\n", ".env": "X=1\n",
                                  "cfg.py": "TOKEN = '" + "abcdefghijklmnop1234'\n"})
    assert main(["--tree", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "scanned 3 files in tree" in out and ".env: forbidden path" in out and "cfg.py:1" in out
    assert "abcdefghijklmnop1234" not in out  # masked


def test_tree_mode_clean_and_bad_rev(tmp_path, monkeypatch, capsys):
    from scan_secrets import main
    _repo(tmp_path, monkeypatch, {"ok.txt": "hello\n"})
    assert main(["--tree", "HEAD"]) == 0
    assert main(["--tree", "no-such-rev"]) == 2

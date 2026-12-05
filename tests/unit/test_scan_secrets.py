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

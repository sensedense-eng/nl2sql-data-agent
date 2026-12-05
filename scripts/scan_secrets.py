"""Scan the git staging area for secrets and files that must never be committed.

Reads blob contents from the index (what would actually be committed), not the working
tree. Matched values are masked in the output. Exit code 1 if anything is found.

    .venv\\Scripts\\python.exe scripts\\scan_secrets.py
"""
from __future__ import annotations

import re
import subprocess
import sys

PATTERNS = {
    "api-key (sk-...)": re.compile(r"\bsk-[A-Za-z0-9]{20,}"),
    "postgres URL with password": re.compile(r"postgres(?:ql)?://[^:\s/@]+:[^@\s]+@"),
    # literal values only: an expression such as $env:PGPASSWORD = [Marshal]::...($bstr)
    # (scripts/setup_db.ps1) starts with '[', '$' or '(' and is not a secret.
    "PGPASSWORD assignment": re.compile(r"PGPASSWORD\s*=\s*['\"]?[^\s'\"$\[(]{4,}"),
    "password/secret/token assignment": re.compile(
        r"(?i)\b[\w-]*(?:password|passwd|secret|api_key|token)\s*[=:]\s*['\"]?[A-Za-z0-9_\-+/=]{12,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "SCRAM verifier": re.compile(r"SCRAM-SHA-256\$\d+:[A-Za-z0-9+/=]{8,}\$"),
}
FORBIDDEN_PATHS = [
    (re.compile(r"(^|/)\.env$|(^|/)\.env\.(?!example$)"), ".env file"),
    (re.compile(r"^data/raw/"), "raw Olist data"),
    (re.compile(r"^data/bird/"), "BIRD data"),
    (re.compile(r"(^|/)\.venv/"), "virtualenv"),
]
MAX_BYTES = 2 * 1024 * 1024


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def mask(s: str) -> str:
    return s[:6] + "***" if len(s) > 6 else "***"


def main() -> int:
    paths = [p for p in git("diff", "--cached", "--name-only", "-z").decode().split("\0") if p]
    findings: list[str] = []
    for path in paths:
        for rx, label in FORBIDDEN_PATHS:
            if rx.search(path):
                findings.append(f"{path}: forbidden path ({label})")
        try:
            blob = git("show", f":{path}")
        except subprocess.CalledProcessError:
            continue  # deleted in index
        if len(blob) > MAX_BYTES:
            findings.append(f"{path}: large file ({len(blob)} bytes)")
        text = blob.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, rx in PATTERNS.items():
                for m in rx.finditer(line):
                    findings.append(f"{path}:{lineno}: {label}: {mask(m.group(0))}")

    print(f"scanned {len(paths)} staged files, {len(PATTERNS)} secret patterns, "
          f"{len(FORBIDDEN_PATHS)} forbidden-path rules")
    for f in findings:
        print("  FOUND", f)
    print("result:", "FAIL" if findings else "clean")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

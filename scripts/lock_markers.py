"""Add platform markers that pip-compile drops (design R9, docs/stage4_plan.md U1).

pip-compile resolves on the current platform and writes pins without the environment markers of the
dependency that pulled them in. A Windows-only package pinned without a marker breaks
`pip install --require-hashes` on the Linux CI. Run after every pip-compile:

    .venv\\Scripts\\pip-compile --generate-hashes --strip-extras requirements.in -o requirements.txt
    .venv\\Scripts\\pip-compile --generate-hashes --strip-extras requirements-dev.in -o requirements-dev.txt
    .venv\\Scripts\\python.exe scripts\\lock_markers.py

`--check` exits 1 if a lock file lacks a marker (used by a unit test).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCKS = ("requirements.txt", "requirements-dev.txt")
# package -> marker, as declared by the package that requires it (mcp: pywin32; sys_platform == "win32")
MARKERS = {"pywin32": 'sys_platform == "win32"'}


def fix(text: str) -> str:
    for pkg, marker in MARKERS.items():
        text = re.sub(rf"^({re.escape(pkg)}==[^\s;\\]+) \\$", rf"\1 ; {marker} \\", text, flags=re.M)
    return text


def missing(text: str) -> list[str]:
    return [pkg for pkg in MARKERS if re.search(rf"^{re.escape(pkg)}==[^\s;\\]+ \\$", text, flags=re.M)]


def main(argv: list[str]) -> int:
    bad = []
    for name in LOCKS:
        path = ROOT / name
        text = path.read_text(encoding="utf-8")
        if "--check" in argv:
            bad += [f"{name}: {p}" for p in missing(text)]
        else:
            path.write_text(fix(text), encoding="utf-8", newline="\n")
    if bad:
        print("missing platform markers:", ", ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

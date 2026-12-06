"""Install the repository's git hooks: point core.hooksPath at scripts/hooks (versioned in git).

    .venv\Scripts\python.exe scripts\install_hooks.py

Afterwards every `git commit` runs scripts/hooks/pre-commit, which scans the staging area with
scripts/scan_secrets.py and refuses the commit on any finding. Idempotent.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOKS = "scripts/hooks"


def main() -> int:
    hook = ROOT / HOOKS / "pre-commit"
    if not hook.exists():
        print(f"missing {hook}")
        return 1
    subprocess.run(["git", "config", "core.hooksPath", HOOKS], cwd=ROOT, check=True)
    got = subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout.strip()
    print(f"core.hooksPath = {got}; pre-commit runs scripts/scan_secrets.py on every commit")
    return 0 if got == HOOKS else 1


if __name__ == "__main__":
    sys.exit(main())

"""Generate the demo API tokens (stage 4, D10) into the git-ignored .env; never prints them.

Keeps tokens that already exist; adds keys that are new in .env.example. Demo-grade only: a token is a
role, with no user, expiry or rotation (docs/stage4_plan.md, "API 层的安全考虑").
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from setup_db import ensure_passwords  # noqa: E402

from data_agent.config import API_TOKEN_KEYS  # noqa: E402


def main() -> int:
    ensure_passwords(dict(API_TOKEN_KEYS))
    print(f"[make_api_tokens] {', '.join(API_TOKEN_KEYS.values())} present in .env (values not shown)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

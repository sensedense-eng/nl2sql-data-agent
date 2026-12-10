"""Paired comparison of two stored BIRD runs (item by item, McNemar exact test).

    python scripts/bird_compare.py <base eval_run_id> <new eval_run_id>

Writes eval/bird/reports/paired_<new>_vs_<base>.md and .json and prints the markdown. Refuses two runs
whose guard files differ, or a run from a dirty working tree (bird.compare.same_guard).
eval/run_bird.py --compare-to <base> does the same automatically after a run.
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.compare import GuardMismatch, write_report  # noqa: E402
from data_agent.bird.store import MetaStore  # noqa: E402
from data_agent.config import load_settings  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    base, new = uuid.UUID(sys.argv[1]), uuid.UUID(sys.argv[2])
    with MetaStore(load_settings()) as store:
        try:
            path, _ = write_report(store, base, new)
        except GuardMismatch as e:
            raise SystemExit(f"not compared: {e}") from None
    print(path.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

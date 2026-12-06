"""Score a BIRD pipeline run as if the guard had not been there (stage 3, calibration F2-1). No LLM.

    python scripts/bird_noguard_rescore.py <eval_run_id> [--json out.json]

The headline ex_official of our system counts a guard-rejected prediction as wrong. The official baseline
has no guard, so for the comparison with the published score this script executes the stored pred SQL of
every guard-rejected item, unchanged, and rescores it with the same scorer (bird.ex.score):
- executed as bird_ro on database bird (search_path bird), one READ ONLY transaction per statement,
  always rolled back, statement_timeout 30 s, extended protocol (one statement only): the database-side
  defences stay on, only the guard is skipped;
- gold executed again the same way (GOLD_MAX_ROWS), pred capped at EVAL_LIMIT rows as in the run.
Also, per blocked item, the decision of the guard as it is now (it may have changed since the run, e.g.
S3-8) and, when it now allows the SQL, the score of the guard-rewritten SQL ("with current guard").
Nothing is written to meta; the result goes to stdout (and --json).
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.data import tables_by_db  # noqa: E402
from data_agent.bird.ex import score  # noqa: E402
from data_agent.bird.lock import load_lock  # noqa: E402
from data_agent.bird.policy import EVAL_LIMIT, GOLD_MAX_ROWS, TIMEOUT_MS, bird_policy  # noqa: E402
from data_agent.bird.run_ex import limit_filled  # noqa: E402
from data_agent.sql import guard  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.db.executor import Executor  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("eval_run_id", type=uuid.UUID)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    settings = load_settings()
    with _meta(settings) as c:
        n, correct = c.execute("SELECT count(*), count(*) FILTER (WHERE correct) FROM meta.eval_item "
                               "WHERE eval_run_id = %s", (args.eval_run_id,)).fetchone()
        blocked = c.execute(
            """SELECT item_id, db_id, difficulty, rule_id, gold_sql, pred_sql FROM meta.eval_item
                WHERE eval_run_id = %s AND blocked_by = 'guard' ORDER BY item_id::int""",
            (args.eval_run_id,)).fetchall()
    tables = tables_by_db(load_lock())
    items = []
    with Executor.for_bird(settings, max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS) as ex:
        for item_id, db_id, diff, rule, gold_sql, pred_sql in blocked:
            gold = ex.run(gold_sql, max_rows=GOLD_MAX_ROWS, timeout_ms=TIMEOUT_MS)
            pred = ex.run(pred_sql, max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS) if pred_sql else None
            s = score(gold, pred)
            g = guard.check(pred_sql or "", bird_policy(db_id, tables))
            now = None
            if g.ok:
                r = limit_filled(g.rewrites, ex.run(g.sql or "", max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS))
                now = score(gold, r).ex_official
            items.append({"item_id": item_id, "db_id": db_id, "difficulty": diff, "rule_id": rule,
                          "guard_now": "allow" if g.ok else f"{g.rule_id}: {g.message}"[:120],
                          "ex_official_with_current_guard": now,
                          "outcome_without_guard": s.outcome, "ex_official_without_guard": s.ex_official,
                          "pred_error": None if pred is None or pred.ok else
                          f"{pred.error_class} {pred.sqlstate}: {pred.error_message}"[:200]})
    gained = sum(i["ex_official_without_guard"] for i in items)
    out = {
        "eval_run_id": str(args.eval_run_id), "items": n,
        "ex_official_with_guard": f"{correct}/{n} = {correct / n:.2%}" if n else None,
        "ex_official_without_guard": f"{correct + gained}/{n} = {(correct + gained) / n:.2%}" if n else None,
        "difference_points": round(100 * gained / n, 2) if n else None,
        "guard_rejected": len(items), "rejected_but_correct_without_guard": gained,
        "now_allowed_by_current_guard": sum(i["guard_now"] == "allow" for i in items),
        "now_allowed_and_correct": sum(bool(i["ex_official_with_current_guard"]) for i in items),
        "rules": dict(Counter(i["rule_id"] for i in items).most_common()),
        "outcomes_without_guard": dict(Counter(i["outcome_without_guard"] for i in items).most_common()),
        "per_item": items,
    }
    print(json.dumps(out, indent=1, ensure_ascii=False))
    if args.json:
        args.json.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

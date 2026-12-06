"""Breakdown of one BIRD pipeline run, from meta (stage 3; used for the DeepSeek calibration, F2-1).

    python scripts/bird_run_report.py <eval_run_id> [--json]

Prints: ex_official over all items (gold failures score 0) and excluding gold failures; by difficulty and
by database; failure categories (one per wrong item, first match wins):
    gold_failure   the gold SQL itself failed (not the model's fault; still 0 under the official rule)
    generation     no SQL was produced (LLM error, no / several code blocks, cannot-answer), rule = error code
    guard          the guard rejected the SQL, rule = guard rule id
    timeout        the SQL ran out of its 30 s
    exec_error     the SQL failed in PostgreSQL
    truncated      more rows than the evaluation LIMIT
    wrong_result   executed fine, result differs (split: "same values, different types" when ex_set holds)
plus wall-clock time (first to last query_run of the run), spend and tokens from eval_run.usage, cache
hits, and how often the reply had several SQL blocks (official-prompt mode takes the last one).
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402


def category(r: dict) -> tuple[str, str | None]:
    d = r["detail"]
    out = d.get("outcome")
    if out in ("gold_error", "gold_timeout", "gold_truncated"):
        return "gold_failure", out
    if r["blocked_by"] == "generation":
        return "generation", r["rule_id"]
    if r["blocked_by"] == "guard" or out == "pred_rejected":
        return "guard", r["rule_id"]
    if out == "pred_timeout":
        return "timeout", None
    if out == "pred_error":
        return "exec_error", (d.get("pred_error") or {}).get("sqlstate") if isinstance(d.get("pred_error"), dict) else None
    if out == "pred_truncated":
        return "truncated", None
    return "wrong_result", "types_only" if d.get("ex_set") else "values"


def rate(c: int, n: int) -> str:
    return f"{c}/{n} = {c / n:.2%}" if n else "—"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("eval_run_id", type=uuid.UUID)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    with _meta(load_settings()) as c:
        run = c.execute("SELECT config_name, llm_model, config, usage, metric, n_total, git_commit, git_dirty "
                        "FROM meta.eval_run WHERE eval_run_id = %s", (args.eval_run_id,)).fetchone()
        cols = ("item_id", "db_id", "difficulty", "correct", "blocked_by", "rule_id", "detail", "run_id")
        rows = [dict(zip(cols, r)) for r in c.execute(
            f"SELECT {', '.join(cols)} FROM meta.eval_item WHERE eval_run_id = %s", (args.eval_run_id,)).fetchall()]
        t0, t1 = c.execute("SELECT min(created_at), max(created_at) FROM meta.query_run WHERE eval_run_id = %s",
                           (args.eval_run_id,)).fetchone()
        multi = c.execute(
            """SELECT count(*) FROM meta.trace_step s JOIN meta.query_run q ON q.run_id = s.run_id
                WHERE q.eval_run_id = %s AND s.step_type = 'generate' AND s.output->>'detail' LIKE 'last of %%'""",
            (args.eval_run_id,)).fetchone()[0]
    name, model, cfg, usage, metric, n_total, commit, dirty = run
    n = len(rows)
    correct = sum(r["correct"] for r in rows)
    gold_fail = [r for r in rows if category(r)[0] == "gold_failure"]
    by_diff: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_db: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        for key, table in ((r["difficulty"], by_diff), (r["db_id"], by_db)):
            table[key][0] += 1
            table[key][1] += bool(r["correct"])
    cats = Counter(category(r)[0] for r in rows if not r["correct"])
    sub = defaultdict(Counter)
    for r in rows:
        if not r["correct"]:
            k, v = category(r)
            sub[k][v or "-"] += 1
    u = usage or {}
    out = {
        "eval_run_id": str(args.eval_run_id), "config_name": name, "model": model, "thinking": cfg.get("thinking"),
        "prompt_version": cfg.get("prompt_version"), "git_commit": commit, "git_dirty": dirty,
        "items_scored": n, "items_planned": n_total, "paused": (metric or {}).get("paused"),
        "ex_official_all": rate(correct, n),
        "ex_official_excluding_gold_failures": rate(correct, n - len(gold_fail)),
        "ex_set": f"{sum(bool(r['detail'].get('ex_set')) for r in rows) / n:.2%}" if n else None,
        "by_difficulty": {k: rate(v[1], v[0]) for k, v in sorted(by_diff.items())},
        "by_db": {k: rate(v[1], v[0]) for k, v in sorted(by_db.items())},
        "wrong_by_category": dict(cats.most_common()),
        "wrong_detail": {k: dict(v.most_common()) for k, v in sub.items()},
        "replies_with_several_sql_blocks": multi,
        "wall_clock": {"first": str(t0), "last": str(t1), "minutes": round((t1 - t0).total_seconds() / 60, 1) if t0 else None},
        "usage": u,
        "mean_per_call": {k: round(u[k] / u["calls"], 1) for k in ("prompt_tokens", "cached_tokens", "output_tokens",
                                                                    "thoughts_tokens") if u.get("calls")},
    }
    print(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

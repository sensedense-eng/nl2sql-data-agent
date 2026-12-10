"""A and A + D-err from one D-err run (S3-16, same-run counterfactual).

    python scripts/bird_counterfactual.py <D-err eval_run_id> [<D-err eval_run_id> ...] [--json out.json]

A repair runs only after a failed first attempt (execution error, timeout, repairable guard rejection), and in
configuration A that first attempt is the final answer, scored wrong. So for every item of a D-err run:
    A correct        = final correct and no repair ran
    A + D-err correct = final correct
The prompt of the first attempt is configuration A's, byte for byte, so the first attempt IS an A run.
The difference is exactly the items fixed by repair; no item can be lost. McNemar exact test on (fixed, 0).

Per run: n, both scores with Wilson 95% intervals, fixed items, triggers, repair results and cost, latency,
breakdown by database and by difficulty. With several runs (e.g. DeepSeek x3): mean and range of each score.
Item ids and numbers only (no BIRD text). Refuses runs without repair_on_error, unfinished or dirty runs.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.compare import mcnemar_exact, wilson  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402


def _key(i: str) -> tuple[int, str]:
    return (int(i), i) if i.isdigit() else (10**9, i)


def _ci(c: int, n: int) -> list[float]:
    return [round(x, 4) for x in wilson(c, n)]


def one(conn, rid: uuid.UUID) -> dict:  # type: ignore[no-untyped-def]
    run = conn.execute("SELECT config, usage, metric, n_total, git_commit, git_dirty, config_name, subset_spec "
                       "FROM meta.eval_run WHERE eval_run_id = %s", (rid,)).fetchone()
    if run is None:
        raise SystemExit(f"no eval_run {rid}")
    config, usage, metric, n_total, commit, dirty, name, spec = run
    if not (config.get("repair") or {}).get("on_error"):
        raise SystemExit(f"{rid} is not a D-err run")
    if dirty:
        raise SystemExit(f"{rid} ran on a dirty working tree")
    rows = conn.execute("SELECT item_id, db_id, difficulty, correct, latency_ms, detail FROM meta.eval_item "
                        "WHERE eval_run_id = %s", (rid,)).fetchall()
    if len(rows) != n_total or (metric or {}).get("paused"):
        raise SystemExit(f"{rid} is not finished ({len(rows)}/{n_total} items)")
    if any((d or {}).get("repair") and d["repair"][0]["trigger"] == "empty" for *_, d in rows):
        raise SystemExit(f"{rid} repaired empty results: the counterfactual does not hold")
    n = len(rows)
    a = sum(1 for _, _, _, c, _, d in rows if c and not (d or {}).get("repair"))
    r = sum(1 for _, _, _, c, _, _ in rows if c)
    fixed = sorted((i for i, _, _, c, _, d in rows if c and (d or {}).get("repair")), key=_key)
    triggered = [(i, d["repair"]) for i, _, _, _, _, d in rows if (d or {}).get("repair")]
    results = Counter(x["result"] for _, reps in triggered for x in reps)
    repair_cost = sum(x.get("cost_usd") or 0 for _, reps in triggered for x in reps)
    by: dict[str, dict] = {}
    for col, idx in (("db", 1), ("difficulty", 2)):
        g: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        for row in rows:
            k, c, d = row[idx], row[3], row[5]
            g[k][0] += 1
            g[k][1] += int(bool(c) and not (d or {}).get("repair"))
            g[k][2] += int(bool(c))
        by[col] = {k: {"n": v[0], "A": v[1], "A+D-err": v[2]} for k, v in sorted(g.items())}
    ms = sorted(x[4] for x in rows if x[4] is not None)
    return {
        "eval_run_id": str(rid), "config_name": name, "git_commit": commit, "subset": spec.get("subset"),
        "llm_model": config.get("llm_model"), "thinking": config.get("thinking"), "n": n,
        "A": {"correct": a, "ex": round(a / n, 4), "wilson95": _ci(a, n)},
        "A+D-err": {"correct": r, "ex": round(r / n, 4), "wilson95": _ci(r, n)},
        "fixed": fixed, "gain": len(fixed), "mcnemar_exact_p": mcnemar_exact(len(fixed), 0),
        "triggered": len(triggered), "triggers": dict(Counter(reps[0]["trigger"] for _, reps in triggered)),
        "repair_calls": sum(results.values()) - results.get("llm_error", 0), "repair_results": dict(results),
        "triggered_not_fixed": sorted((i for i, _ in triggered if i not in fixed), key=_key),
        "cost_usd": (usage or {}).get("cost_usd"), "repair_cost_usd": round(repair_cost, 6),
        "calls": (usage or {}).get("calls"), "prompt_tokens": (usage or {}).get("prompt_tokens"),
        "cached_tokens": (usage or {}).get("cached_tokens"), "thoughts_tokens": (usage or {}).get("thoughts_tokens"),
        "latency_ms": {"median": round(statistics.median(ms)), "p90": ms[int(round(0.9 * (len(ms) - 1)))],
                       "max": ms[-1], "sum_s": round(sum(ms) / 1000)},
        "by": by,
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=uuid.UUID, nargs="+")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    with _meta(load_settings()) as conn:
        out: dict = {"runs": [one(conn, r) for r in args.runs]}
    if len(out["runs"]) > 1:
        def spread(key: str) -> dict:
            v = [x[key]["correct"] for x in out["runs"]]
            return {"values": v, "mean": round(statistics.mean(v), 2), "min": min(v), "max": max(v)}
        out["summary"] = {"A": spread("A"), "A+D-err": spread("A+D-err"),
                          "gain": [x["gain"] for x in out["runs"]]}
    text = json.dumps(out, indent=1, ensure_ascii=False)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

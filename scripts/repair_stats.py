"""Self-repair statistics for stored runs (BIRD bird_ex or Olist olist_golden), from meta.eval_item.detail.

    python scripts/repair_stats.py <repair eval_run_id> [<baseline eval_run_id>] [--json out.json]

Per repair run:
- triggers: items whose first attempt failed in a repairable way, by trigger (error / timeout / guard / empty);
- repair calls and their results (executed / unchanged / no_sql / invalidated / llm_error);
- fixed: items where a repair ran and the final answer is correct ("success");
- extra cost: the cost of the repair calls alone (sum, per repair call, per triggered item);
- within-run counterfactual: a repair only runs after a failed first attempt (error, timeout, rejection,
  empty), so without repair those items score exactly as their first attempt. With repair_on_error only, that
  first attempt is wrong by definition, so "A from the same run" = correct and not triggered. Items fixed by
  repair are the exact gain; there can be no loss. (With repair_on_empty an empty first result can be the
  right answer, so the counterfactual is not computed for runs that repaired an empty result.)
- latency per item (eval_item.latency_ms: gold execution + prediction for BIRD, prediction only for Olist):
  mean, median, p90, max; and for the baseline run when given.
Item ids and numbers only.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402


def _key(i: str) -> tuple[int, str]:
    return (int(i), i) if i.isdigit() else (10**9, i)


def latency(ms: list[int]) -> dict[str, float | int | None]:
    if not ms:
        return {"n": 0}
    s = sorted(ms)
    return {"n": len(s), "mean_ms": round(statistics.mean(s)), "median_ms": round(statistics.median(s)),
            "p90_ms": s[min(len(s) - 1, int(round(0.9 * (len(s) - 1))))], "max_ms": s[-1], "sum_s": round(sum(s) / 1000, 1)}


def stats(conn, rid: uuid.UUID) -> dict:  # type: ignore[no-untyped-def]
    rows = conn.execute("SELECT item_id, correct, latency_ms, detail FROM meta.eval_item WHERE eval_run_id = %s",
                        (rid,)).fetchall()
    usage = conn.execute("SELECT usage, config_name, kind FROM meta.eval_run WHERE eval_run_id = %s", (rid,)).fetchone()
    triggers: Counter[str] = Counter()
    results: Counter[str] = Counter()
    items: dict[str, dict] = {}
    repair_cost, calls = 0.0, 0
    any_empty = False
    for item_id, correct, _, d in rows:
        reps = (d or {}).get("repair") or []
        if not reps:
            continue
        triggers[reps[0]["trigger"]] += 1
        any_empty |= any(r["trigger"] == "empty" for r in reps)
        for r in reps:
            results[r["result"]] += 1
            if r.get("cost_usd") is not None:
                repair_cost += r["cost_usd"]
            if r["result"] != "llm_error":
                calls += 1
        items[item_id] = {"correct": bool(correct), "chain": [(r["trigger"], r["result"], r.get("status_after"))
                                                              for r in reps]}
    fixed = sorted((i for i, x in items.items() if x["correct"]), key=_key)
    out = {"eval_run_id": str(rid), "config_name": usage[1], "kind": usage[2], "n": len(rows),
           "correct": sum(bool(c) for _, c, _, _ in rows), "triggered_items": len(items),
           "triggers": dict(triggers), "repair_calls": calls, "results": dict(results),
           "fixed_items": fixed, "fixed": len(fixed),
           "repair_cost_usd": round(repair_cost, 6), "run_cost_usd": (usage[0] or {}).get("cost_usd"),
           "cost_per_repair_call_usd": round(repair_cost / calls, 6) if calls else None,
           "cost_per_triggered_item_usd": round(repair_cost / len(items), 6) if items else None,
           "items": {i: items[i] for i in sorted(items, key=_key)},
           "latency": latency([ms for _, _, ms, _ in rows if ms is not None]),
           "latency_triggered": latency([ms for i, _, ms, _ in rows if i in items and ms is not None])}
    if not any_empty:
        out["counterfactual_without_repair"] = out["correct"] - len(fixed)
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("run", type=uuid.UUID)
    ap.add_argument("baseline", type=uuid.UUID, nargs="?")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    with _meta(load_settings()) as conn:
        s = stats(conn, a.run)
        if a.baseline:
            rows = conn.execute("SELECT latency_ms FROM meta.eval_item WHERE eval_run_id = %s", (a.baseline,)).fetchall()
            s["baseline_latency"] = latency([r[0] for r in rows if r[0] is not None])
    if a.json:
        a.json.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(s, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

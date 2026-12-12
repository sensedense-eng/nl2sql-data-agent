"""Tables of the F3 evaluation from eval/olist/f3/results.json and meta.eval_item (offline, no LLM call).

    python scripts/f3_report.py [--results eval/olist/f3/results.json] > eval/olist/f3/tables.md

- score of every run under the lenient (main) and the strict metric, and the lenient score with row order ignored
- noise baseline: questions that flip between two runs of the same configuration
- paired comparison by question: round i of a configuration against round i of A; then the majority of 3 rounds
  with McNemar's exact test
- per question: right / wrong in the output format / wrong in the output form / wrong in metric or logic
- the two conclusion wordings
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from data_agent.bird.compare import noise_baseline, paired  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402

BASE = "A"
MARK = {"right": "✓", "format": "格式", "output_form": "形式", "logic": "口径/逻辑"}
PAIRS = [("A+glossary", BASE), ("A+glossary-text", BASE), ("A+values", BASE), ("D-all", BASE),
         ("A+glossary", "A+glossary-text")]


def table(head: list[str], rows: list[list[object]]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
                      *("| " + " | ".join(str(c) for c in r) + " |" for r in rows)]) + "\n"


def per_round(scores: list[int]) -> str:
    return "/".join(map(str, scores)) + f" ({sum(scores) / len(scores):.2f})"


def order_ignored(d: dict) -> bool:  # type: ignore[type-arg]
    return d["lenient"] or d["why"] == ["row_order"]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=ROOT / "eval" / "olist" / "f3" / "results.json")
    doc = json.loads(ap.parse_args().results.read_text(encoding="utf-8"))
    runs: dict[str, list[dict[str, dict]]] = defaultdict(list)  # type: ignore[type-arg]
    with _meta(load_settings()) as conn:
        for r in doc["runs"]:
            items = {i: {**d, "status": st, "attempts": a} for i, d, st, a in conn.execute(
                "SELECT item_id, detail, pred_status, attempts FROM meta.eval_item WHERE eval_run_id = %s ORDER BY item_id",
                (uuid.UUID(r["eval_run_id"]),))}
            runs[r["config"]].append({"id": r["eval_run_id"], "cost": r["cost_usd"], "items": items})
    print(f"status: {doc['status']}; commit {doc['git_commit'][:7]}; usage {doc['usage']}\n")

    metrics = {"lenient": lambda d: d["lenient"], "strict": lambda d: d["ex_set"], "order ignored": order_ignored}
    print("## Scores\n")
    print(table(["config", *(f"{m} r1/r2/r3 (mean)" for m in metrics), "error types (all rounds)", "repairs", "cost $"], [
        [c, *(per_round([sum(f(d) for d in r["items"].values()) for r in rs]) for f in metrics.values()),
         dict(Counter(d["error_type"] for r in rs for d in r["items"].values())),
         sum(d["attempts"] - 1 for r in rs for d in r["items"].values()), f"{sum(r['cost'] for r in rs):.5f}"]
        for c, rs in runs.items()]))

    for m in ("lenient", "strict"):
        f = metrics[m]
        maps = {c: [(r["id"][:8], {i: f(d) for i, d in r["items"].items()}) for r in rs] for c, rs in runs.items()}
        nb = noise_baseline(maps)
        print(f"## Noise and paired comparison, {m}\n")
        print(table(["config", "flips between its own rounds (1-2, 1-3, 2-3)", "questions that ever flipped"], [
            [c, [p["flips"] for p in x["pairs"]], ", ".join(x["items_ever_flipped"]) or "-"] for c, x in nb["configs"].items()]))
        rows = []
        for new, base in PAIRS:
            if new not in maps or base not in maps:
                continue
            per = [paired(b, n) for (_, b), (_, n) in zip(maps[base], maps[new])]
            maj = [{i: sum(x[i] for _, x in maps[c]) * 2 > len(maps[c]) for i in maps[c][0][1]} for c in (base, new)]
            p = paired(*maj)
            rows.append([f"{new} vs {base}",
                         ", ".join(f"+{len(x['new_right_base_wrong'])}/-{len(x['new_wrong_base_right'])}" for x in per),
                         f"+{len(p['new_right_base_wrong'])}/-{len(p['new_wrong_base_right'])}", p["mcnemar_exact_p"],
                         ", ".join(p["new_right_base_wrong"]) or "-", ", ".join(p["new_wrong_base_right"]) or "-"])
        print(table(["pair", "per round (gained/lost)", "majority", "McNemar p", "gained", "lost"], rows))

    print("## Per question (rounds 1-3)\n")

    def cell(ds: list[dict]) -> str:  # type: ignore[type-arg]
        marks = [MARK[d["error_type"]] + (f"({'+'.join(d['why'])})" if d["why"] else "")
                 + ("" if d["status"] == "ok" else f"[{d['status']}]") for d in ds]
        return marks[0] if len(set(marks)) == 1 else " · ".join(marks)

    ids = list(runs[BASE][0]["items"])
    print(table(["question", *runs], [[i, *(cell([r["items"][i] for r in rs]) for rs in runs.values())] for i in ids]))

    print("## Conclusion wordings on the gold results\n")
    by: dict[str, list[dict]] = defaultdict(list)  # type: ignore[type-arg]
    for p in doc["present"]:
        by[p["version"]].append(p)
    print(table(["version", "conclusions", "by LLM", "template (reason)", "replies passing check v2", "replies passing current check",
                 "regional: sentences stating the scope", "cost $"], [
        [v, len(ps), sum(p["source"] == "llm" for p in ps),
         dict(Counter(p["fallback_reason"] for p in ps if p["fallback_reason"])),
         f"{sum(bool(p['numcheck_v2_ok']) for p in ps)}/{sum(p['llm_text'] is not None for p in ps)}",
         f"{sum(bool(p['numcheck_now_ok']) for p in ps)}/{sum(p['llm_text'] is not None for p in ps)}",
         dict(Counter(scope_sentences(p["conclusion"]) for p in ps if p["scoped"])),
         f"{sum(p['cost_usd'] or 0 for p in ps):.5f}"] for v, ps in by.items()]))
    return 0


def scope_sentences(text: str) -> int:
    parts = text.replace("！", "。").replace("\n", "。").replace("（说明", "。（说明").split("。")
    return sum(any(m in s for m in ("权限", "部分地区", "可查看")) for s in parts)


if __name__ == "__main__":
    sys.exit(main())

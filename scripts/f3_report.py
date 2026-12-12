"""Tables of the F3 evaluation from eval/olist/f3/*.json and meta.eval_item (offline, no LLM call).

    python scripts/f3_report.py > eval/olist/f3/tables.md

Every stored prediction is executed again and scored with the current rules; the strict score and the score under
the first row order rule must equal what the run recorded, otherwise the script stops.
- score of every run under the lenient (main) and the strict metric, and under the first lenient rule (row order
  counts whenever gold_sql has ORDER BY)
- the same tables with f3_late_vs_score replaced by the runs of its revised question
- noise baseline: questions that flip between two runs of the same configuration
- paired comparison by question: round i of a configuration against round i of A; then the majority of 3 rounds
  with McNemar's exact test
- per question: right / wrong in the output format / wrong in the output form / wrong in metric or logic
- the two conclusion wordings
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from data_agent.bird.compare import noise_baseline, paired  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.db.executor import Executor  # noqa: E402
from data_agent.evaluation import lenient as ln  # noqa: E402
from data_agent.evaluation.golden import COLLOQUIAL_PATH, ROLE_OF_ACCOUNT, compare, load_items  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402
from data_agent.present import conclude, numcheck  # noqa: E402

BASE = "A"
MARK = {"right": "✓", "format": "格式", "output_form": "形式", "logic": "口径/逻辑"}
PAIRS = [("A+glossary", BASE), ("A+glossary-text", BASE), ("A+values", BASE), ("D-all", BASE),
         ("A+glossary", "A+glossary-text")]


def table(head: list[str], rows: list[list[object]]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
                      *("| " + " | ".join(str(c) for c in r) + " |" for r in rows)]) + "\n"


def per_round(scores: list[int]) -> str:
    return "/".join(map(str, scores)) + f" ({sum(scores) / len(scores):.2f})"


Runs = dict[str, list[dict[str, Any]]]
METRICS = {"lenient": lambda d: d["lenient"], "strict": lambda d: d["ex_set"],
           "lenient, first row order rule": lambda d: d["lenient_gold_order"]}


def rescored(doc: dict[str, Any], settings: Any) -> Runs:
    """config -> its rounds, every item scored again from the stored SQL."""
    items = {it["id"]: it for it in load_items(path=COLLOQUIAL_PATH)[0]}
    runs: Runs = defaultdict(list)
    executors = {r: Executor.for_role(settings, r) for r in ("hq", "sp", "rj")}
    gold: dict[str, Any] = {}
    try:
        with _meta(settings) as conn:
            for r in doc["runs"]:
                out = {}
                for iid, old, status, attempts, sql in conn.execute(
                        "SELECT item_id, detail, pred_status, attempts, pred_sql FROM meta.eval_item "
                        "WHERE eval_run_id = %s ORDER BY item_id", (uuid.UUID(r["eval_run_id"]),)):
                    it = items[iid]
                    ex = executors[ROLE_OF_ACCOUNT[it["role"]]]
                    g = gold.setdefault(iid, ex.run(it["gold_sql"]))
                    p = ex.run(sql) if status in ("ok", "empty") else None
                    strict = p is not None and compare(g.rows, p.rows).ex_set
                    new = (ln.score(g.rows, p.rows, g.columns, it["gold_sql"],
                                    order_matters=bool(it.get("order_matters")), strict=strict)
                           if p is not None else ln.NO_RESULT).as_dict()
                    first = old.get("lenient_gold_order", old["lenient"])      # the first runs stored only that rule
                    if (strict, new["lenient_gold_order"]) != (old["ex_set"], first):
                        raise SystemExit(f"{r['eval_run_id']} {iid}: the rescored result differs from the recorded one")
                    out[iid] = {**old, **new, "status": status, "attempts": attempts}
                runs[r["config"]].append({"id": r["eval_run_id"], "cost": r["cost_usd"], "items": out})
    finally:
        for e in executors.values():
            e.close()
    return runs


def replace_items(runs: Runs, fix: Runs) -> Runs:
    return {c: [{**r, "items": {**r["items"], **f["items"]}} for r, f in zip(rs, fix[c], strict=True)]
            for c, rs in runs.items()}


def sql_tables(runs: Runs) -> None:
    print("### Scores\n")
    print(table(["config", *(f"{m} r1/r2/r3 (mean)" for m in METRICS), "error types (all rounds)", "repairs"], [
        [c, *(per_round([sum(f(d) for d in r["items"].values()) for r in rs]) for f in METRICS.values()),
         dict(Counter(d["error_type"] for r in rs for d in r["items"].values())),
         sum(d["attempts"] - 1 for r in rs for d in r["items"].values())]
        for c, rs in runs.items()]))
    for m, f in METRICS.items():
        maps = {c: [(r["id"][:8], {i: f(d) for i, d in r["items"].items()}) for r in rs] for c, rs in runs.items()}
        nb = noise_baseline(maps)
        print(f"### Noise and paired comparison, {m}\n")
        print(table(["config", "flips between its own rounds (1-2, 1-3, 2-3)", "questions that ever flipped"], [
            [c, [p["flips"] for p in x["pairs"]], ", ".join(x["items_ever_flipped"]) or "-"] for c, x in nb["configs"].items()]))
        rows = []
        for new, base in PAIRS:
            per = [paired(b, n) for (_, b), (_, n) in zip(maps[base], maps[new])]
            maj = [{i: sum(x[i] for _, x in maps[c]) * 2 > len(maps[c]) for i in maps[c][0][1]} for c in (base, new)]
            p = paired(*maj)
            rows.append([f"{new} vs {base}",
                         ", ".join(f"+{len(x['new_right_base_wrong'])}/-{len(x['new_wrong_base_right'])}" for x in per),
                         f"+{len(p['new_right_base_wrong'])}/-{len(p['new_wrong_base_right'])}", p["mcnemar_exact_p"],
                         ", ".join(p["new_right_base_wrong"]) or "-", ", ".join(p["new_wrong_base_right"]) or "-"])
        print(table(["pair", "per round (gained/lost)", "majority", "McNemar p", "gained", "lost"], rows))

    print("### Per question (rounds 1-3)\n")

    def cell(ds: list[dict[str, Any]]) -> str:
        marks = [MARK[d["error_type"]] + (f"({'+'.join(d['why'])})" if d["why"] else "")
                 + ("" if d["status"] == "ok" else f"[{d['status']}]") for d in ds]
        return marks[0] if len(set(marks)) == 1 else " · ".join(marks)

    ids = list(runs[BASE][0]["items"])
    print(table(["question", *runs], [[i, *(cell([r["items"][i] for r in rs]) for rs in runs.values())] for i in ids]))


def present_table(doc: dict[str, Any], gold: dict[str, Any], questions: dict[str, str]) -> None:
    """The replies of one run under the number check they were written with, and under the current one."""
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in doc["present"]:
        by[p["version"]].append(p)

    def blocked_now(p: dict[str, Any]) -> bool:
        rows = gold[p["id"]].rows
        return not numcheck.check(p["llm_text"], rows, question=questions[p["id"]],
                                  shown=min(len(rows), conclude.MAX_PROMPT_ROWS)).ok
    print(table(["version", "conclusions", "by LLM", "template (reason)", "replies blocked by its own check",
                 "replies blocked by the current check", "regional: sentences stating the scope",
                 "regional: replies giving the scope as a reason", "cost $"], [
        [v, len(ps), sum(p["source"] == "llm" for p in ps),
         dict(Counter(p["fallback_reason"] for p in ps if p["fallback_reason"])),
         sum(p["fallback_reason"] == "numcheck" for p in ps),
         sum(blocked_now(p) for p in ps if p["llm_text"]),
         dict(Counter(scope_sentences(p["conclusion"]) for p in ps if p["scoped"])),
         sum(bool(REASON.search(p["llm_text"] or "")) for p in ps if p["scoped"]),
         f"{sum(p['cost_usd'] or 0 for p in ps):.5f}"] for v, ps in by.items()]))


# "...可能是权限范围所致", "可能受权限范围限制", "因权限..."
REASON = re.compile(r"(可能|因|由于)[^。；]*权限|权限[^。；]*(所致|导致|造成|限制|所限)")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path, default=ROOT / "eval" / "olist" / "f3")
    folder = ap.parse_args().dir
    settings = load_settings()
    first, fix, pres = (json.loads((folder / n).read_text(encoding="utf-8")) if (folder / n).exists() else None
                        for n in ("results.json", "results_revised_item.json", "results_present_v5.json"))
    for name, doc in (("first run", first), ("revised item", fix), ("present v4 / v5", pres)):
        if doc:
            print(f"{name}: {doc['status']}; commit {doc['git_commit'][:7]}; usage {doc['usage']}\n")
    runs = rescored(first, settings)
    print("cost of the first run by configuration: "
          + ", ".join(f"{c} ${sum(r['cost'] for r in rs):.5f}" for c, rs in runs.items()) + "\n")
    print("## Original 15 questions\n")
    sql_tables(runs)
    if fix:
        print("## With f3_late_vs_score replaced by its revised version (question and glossary changed after the results)\n")
        sql_tables(replace_items(runs, rescored(fix, settings)))
    items = load_items(path=COLLOQUIAL_PATH)[0]
    gold = {}
    for it in items:
        with Executor.for_role(settings, ROLE_OF_ACCOUNT[it["role"]]) as ex:
            gold[it["id"]] = ex.run(it["gold_sql"])
    questions = {it["id"]: it["question"] for it in items}
    for title, doc in (("first run", first), ("after the present-v5 changes", pres)):
        if doc:
            print(f"## Conclusions on the gold results, {title}\n")
            present_table(doc, gold, questions)
    return 0


def scope_sentences(text: str) -> int:
    parts = text.replace("！", "。").replace("\n", "。").replace("（说明", "。（说明").split("。")
    return sum(any(m in s for m in ("权限", "部分地区", "可查看")) for s in parts)


if __name__ == "__main__":
    sys.exit(main())

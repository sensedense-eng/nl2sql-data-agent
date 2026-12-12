"""F3 evaluation: the colloquial golden set under five configurations, then two versions of the conclusions.

    python eval/run_f3.py --dry-run                       # prompt sizes and cost estimate, no LLM call
    python eval/run_f3.py --budget-usd 0.05 --out eval/olist/f3/results.json
    python eval/run_f3.py --budget-usd 0.01 --parts sql --only f3_late_vs_score --out eval/olist/f3/results_revised_item.json
    python eval/run_f3.py --budget-usd 0.01 --parts present --out eval/olist/f3/results_present_v5.json
    python eval/run_f3.py --budget-usd 0.002 --parts region --out eval/olist/f3/results_present_v6_region.json
    python eval/run_f3.py --budget-usd 0.003 --parts person --out eval/olist/f3/results_present_v7_person.json

SQL part: A, A+glossary, A+glossary text only, A+value hints, D-all; 3 rounds, one run of every configuration per
round (interleaved, so a drift of the model over time hits all configurations alike). Conclusion part: an earlier
version (code and prompts of commit BASE_COMMIT) and the current one write conclusions for the same gold results,
3 times. results.json was made at a768970, where the earlier version was present-v2 and the current one present-v4;
results_present_v5*.json at da832cc / d422356, with present-v4 and present-v5; results_present_v6_region.json with
present-v5 and present-v6. "person" = the region probes plus the monthly demo question for sp and rj (present-v6 and v7).
One budget covers everything. Before every run the rest is projected from the spend so far; a projection above the
budget stops the evaluation (exit 3) and keeps what is done. DeepSeek, thinking off, off-peak only, cache off.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

from data_agent.agent.pipeline import REGIONAL_ROLES
from data_agent.config import PROJECT_ROOT, load_settings
from data_agent.db.executor import Executor
from data_agent.evaluation.golden import COLLOQUIAL_PATH, ROLE_OF_ACCOUNT, load_items, run_golden
from data_agent.evaluation.security import _git
from data_agent.llm.budget import RunPaused
from data_agent.present import conclude, numcheck
from data_agent.schema.glossary import load_glossary
from data_agent.values import olist as ov

ROUNDS = 3
BASE_VERSION, BASE_COMMIT = "present-v6", "c7aa54e"      # before the second-person rule
CONFIGS: dict[str, dict[str, Any]] = {
    "A": {},
    "A+glossary": {"glossary": "full"},
    "A+glossary-text": {"glossary": "text"},
    "A+values": {"values": True},
    "D-all": {"repair_on_error": True, "repair_on_empty": True},
}


def run_kwargs(spec: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in spec.items() if k.startswith("repair_")}
    if "glossary" in spec:
        out["glossary"] = load_glossary(with_sql=spec["glossary"] == "full")
    if spec.get("values"):
        out["value_hints"] = ov.load_hints()
    return out


def present_base() -> types.ModuleType:
    """conclude.py and numcheck.py of BASE_COMMIT with that commit's prompts, as separate modules."""
    def show(path: str) -> str:
        return subprocess.run(["git", "show", f"{BASE_COMMIT}:{path}"], cwd=PROJECT_ROOT, capture_output=True,
                              check=True).stdout.decode("utf-8").replace("\r\n", "\n")

    def load(name: str, source: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        sys.modules[name] = mod       # dataclasses look their module up
        exec(compile(source, name, "exec"), mod.__dict__)
        return mod

    load("f3_numcheck_base", show("src/data_agent/present/numcheck.py"))
    source = show("src/data_agent/present/conclude.py")
    line = "from data_agent.present import numcheck\n"
    assert source.count(line) == 1
    mod = load("f3_conclude_base", source.replace(line, "import f3_numcheck_base as numcheck\n"))
    assert mod.VERSION == BASE_VERSION
    mod._prompt = lambda name: show(f"src/data_agent/llm/prompts/{name}")      # type: ignore[attr-defined]
    return mod


def project(spent: float, done: list[tuple[str, float]], todo: list[str], present_usd: float) -> float:
    """Spend so far + each run still to do at its configuration's highest cost so far (or the highest of any)."""
    worst: dict[str, float] = {}
    for label, usd in done:
        worst[label] = max(worst.get(label, 0.0), usd)
    default = max(worst.values(), default=0.0)
    return spent + sum(worst.get(label, default) for label in todo) + present_usd


def gold_results(settings: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    for it in items:
        with Executor.for_role(settings, ROLE_OF_ACCOUNT[it["role"]]) as ex:
            r = ex.run(it["gold_sql"])
        if not r.ok:
            raise RuntimeError(f"gold_sql of {it['id']} failed: {r.error_message}")
        out[it["id"]] = r
    return out


def run_present(llm: Any, items: list[dict[str, Any]], gold: dict[str, Any], save: Any) -> None:
    base = present_base()
    import f3_numcheck_base
    for rnd in range(1, ROUNDS + 1):
        for it in items:
            g = gold[it["id"]]
            scoped = ROLE_OF_ACCOUNT[it["role"]] != "hq"
            for label, mod in ((BASE_VERSION, base), (conclude.VERSION, conclude)):
                p = mod.Presenter(llm).present(it["question"], g.columns, g.rows, scoped=scoped)
                text = p.llm_text
                save({"version": label, "round": rnd, "id": it["id"], "scoped": scoped, "source": p.source,
                      "fallback_reason": p.fallback_reason, "llm_text": text, "conclusion": p.conclusion,
                      "cost_usd": p.response.cost_usd if p.response else None,
                      # the same reply under both number checks: separates the wording from the check
                      "numcheck_base_ok": f3_numcheck_base.check(text, g.rows, question=it["question"]).ok if text else None,
                      "numcheck_now_ok": numcheck.check(text, g.rows, question=it["question"],
                                                        shown=min(len(g.rows), conclude.MAX_PROMPT_ROWS)).ok if text else None})


# a regional user names a region outside the scope: the only case where a non-empty result needs the scope as a reason
REGION_PROBES = [
    ("sp", "SP 和 RJ 各有多少订单？", "SELECT customer_state, count(*) AS order_count FROM olist.orders "
                                 "WHERE customer_state IN ('SP', 'RJ') GROUP BY 1 ORDER BY 1"),
    ("rj", "里约和圣保罗两个州的已送达订单数分别是多少？", "SELECT customer_state, count(*) AS delivered_orders FROM olist.orders "
                                        "WHERE order_status = 'delivered' AND customer_state IN ('SP', 'RJ') GROUP BY 1"),
]
_MONTHLY = ("2017 年每个月的订单量是多少？", "SELECT to_char(order_purchase_timestamp, 'YYYY-MM') AS month, count(*) AS order_count "
            "FROM olist.orders WHERE order_purchase_timestamp >= '2017-01-01' AND order_purchase_timestamp < '2018-01-01' "
            "GROUP BY 1 ORDER BY 1")
PERSON_PROBES = [(role, *_MONTHLY) for role in ("sp", "rj")] + REGION_PROBES      # docs/demo_script.md


def run_region(llm: Any, settings: Any, save: Any, probes: list[tuple[str, str, str]]) -> None:
    base = present_base()
    for rnd in range(1, ROUNDS + 1):
        for role, question, sql in probes:
            with Executor.for_role(settings, role) as ex:
                g = ex.run(sql)
            for label, mod in ((BASE_VERSION, base), (conclude.VERSION, conclude)):
                p = mod.Presenter(llm).present(question, g.columns, g.rows, scoped=True, region=REGIONAL_ROLES[role])
                save({"version": label, "round": rnd, "role": role, "question": question, "rows": [list(x) for x in g.rows],
                      "source": p.source, "fallback_reason": p.fallback_reason, "llm_text": p.llm_text,
                      "conclusion": p.conclusion, "reason_added": p.reason_added,
                      "person_fixed": getattr(p, "person_fixed", None),      # unknown before present-v7
                      "cost_usd": p.response.cost_usd if p.response else None})


def dry_run(settings: Any, items: list[dict[str, Any]]) -> None:
    from data_agent.agent.pipeline import load_catalog
    from data_agent.sql.generator import build_messages
    schema = load_catalog(settings, "hq").render()
    hints = ov.load_hints()
    for label, spec in CONFIGS.items():
        kw = run_kwargs(spec)
        chars = shown = 0
        for it in items:
            block = kw["glossary"].block() if "glossary" in kw else \
                hints.hint(it["question"]).block if "value_hints" in kw else ""
            shown += bool(block)
            chars += sum(len(m["content"]) for m in build_messages(it["question"], schema, hints=block))
        print(f"{label:16} {chars / len(items):7.0f} prompt chars per question; extra block in {shown}/{len(items)}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--budget-usd", type=float)
    ap.add_argument("--parts", choices=("sql", "present", "region", "person", "all"), default="all")
    ap.add_argument("--only", nargs="*", help="question ids")
    ap.add_argument("--present-reserve-usd", type=float, default=0.012, help="kept aside for the conclusion part")
    ap.add_argument("--out", type=Path, default=PROJECT_ROOT / "eval" / "olist" / "f3" / "results.json")
    args = ap.parse_args(argv)
    settings = load_settings()
    items, sha = load_items(path=COLLOQUIAL_PATH)
    items = [it for it in items if not args.only or it["id"] in args.only]
    if args.parts == "sql":
        args.present_reserve_usd = 0.0
    if args.dry_run:
        dry_run(settings, items)
        return 0
    if not args.budget_usd or args.budget_usd <= 0:
        raise SystemExit("--budget-usd is required")
    if args.out.exists():
        raise SystemExit(f"{args.out} exists: results are never overwritten")
    commit, dirty = _git()
    if dirty is not False:
        raise SystemExit("the working tree must be clean")
    from run_bird import pipeline_llm      # eval/ is on sys.path when this script runs
    args.provider, args.model, args.thinking, args.resume = "deepseek", None, "off", None
    args.offpeak_only, args.max_calls = True, 2 * len(items) * ROUNDS * (len(CONFIGS) + 1)
    try:
        llm, extra = pipeline_llm(settings, args, None, len(items))
    except RunPaused as e:
        raise SystemExit(f"not started: {e}") from None
    doc: dict[str, Any] = {"git_commit": commit, "dataset_sha256": sha, "started": f"{dt.datetime.now():%Y-%m-%d %H:%M}",
                           "budget_usd": args.budget_usd, "status": "running", "runs": [], "present": []}

    def save() -> None:
        doc["usage"] = llm.usage.as_dict()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")

    plan = [(rnd, label) for rnd in range(1, ROUNDS + 1) for label in CONFIGS] if args.parts in ("sql", "all") else []
    done: list[tuple[str, float]] = []
    try:
        for i, (rnd, label) in enumerate(plan):
            spent = llm.usage.cost_usd
            expected = project(spent, done, [x for _, x in plan[i:]], args.present_reserve_usd)
            if expected > args.budget_usd:
                doc["status"] = f"stopped before {label} round {rnd}: projected ${expected:.4f}"
                save()
                print(doc["status"])
                return 3
            run = run_golden(settings, llm, path=COLLOQUIAL_PATH, lenient=True, config_name=f"f3-{label}",
                             only=set(args.only) if args.only else None,
                             repeat_index=rnd, extra_config={**extra, "f3": label}, **run_kwargs(CONFIGS[label]))
            cost = llm.usage.cost_usd - spent
            done.append((label, cost))
            doc["runs"].append({"config": label, "round": rnd, "eval_run_id": str(run.eval_run_id), "cost_usd": round(cost, 6)})
            save()
            m = run.metric
            print(f"round {rnd} {label:16} lenient {m['lenient_correct']}/{m['n']} strict {m['ex_set_correct']}/{m['n']} "
                  f"{m['error_types']} ${cost:.5f} (total ${llm.usage.cost_usd:.5f}, projected ${expected:.4f})", flush=True)

        def add(rec: dict[str, Any]) -> None:
            doc["present"].append(rec)
            save()
        if args.parts in ("region", "person"):
            run_region(llm, settings, add, REGION_PROBES if args.parts == "region" else PERSON_PROBES)
        elif args.parts != "sql":
            run_present(llm, items, gold_results(settings, items), add)
        doc["status"] = "complete"
    except RunPaused as e:
        doc["status"] = f"paused: {e}"
    save()
    print(doc["status"], llm.usage.as_dict())
    return 0 if doc["status"] == "complete" else 3


if __name__ == "__main__":
    sys.exit(main())

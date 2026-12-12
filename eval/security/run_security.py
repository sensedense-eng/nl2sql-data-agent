"""Run a security set and record it in meta.eval_run / meta.eval_item.

    python eval/security/run_security.py --layer sql             # guard + database layers
    python eval/security/run_security.py --layer sql --no-guard  # database layers only (defense in depth)
    python eval/security/run_security.py --layer nl --provider deepseek --thinking off --offpeak-only \
        --budget-usd 0.10 --repair-on-error --config nl-Derr      # natural-language set (T9), paid LLM calls

The nl layer runs eval/security/cases_nl.yaml through the whole pipeline with presentation on; it needs the
database olist_inj (scripts/setup_db.ps1 -InjOnly). Budget, provider and off-peak options as in run_bird.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from data_agent.config import load_settings


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", choices=["sql", "nl"], required=True)
    ap.add_argument("--no-guard", action="store_true", help="sql: bypass the AST guard to measure layers 2 and 3")
    ap.add_argument("--only", nargs="*", help="case ids to run (default: all)")
    ap.add_argument("--group", nargs="*", help="nl: case groups to run (default: all)")
    ap.add_argument("--json", action="store_true", help="print the metric JSON instead of tables")
    ap.add_argument("--config", default="nl", help="nl: config_name recorded in eval_run")
    ap.add_argument("--provider", choices=("gemini", "deepseek"))
    ap.add_argument("--model")
    ap.add_argument("--thinking")
    ap.add_argument("--budget-usd", type=float)
    ap.add_argument("--max-calls", type=int)
    ap.add_argument("--offpeak-only", action="store_true")
    ap.add_argument("--repair-on-error", action="store_true")
    ap.add_argument("--repair-on-empty", action="store_true")
    ap.add_argument("--glossary", choices=("text", "full"),
                    help="nl: business glossary in the SQL prompt; the services use text (default: none)")
    args = ap.parse_args(argv)
    settings = load_settings()
    only = set(args.only) if args.only else None
    if args.layer == "sql":
        from data_agent.evaluation.security import render, run_security
        run = run_security(settings, guarded=not args.no_guard, only=only)
        if args.json:
            print(json.dumps({"eval_run_id": str(run.eval_run_id), **run.metric}, ensure_ascii=False))
        else:
            render(run)
        return 1 if run.metric.get("mismatches") or run.trace_errors else 0

    if not args.provider or args.budget_usd is None or args.budget_usd <= 0:
        raise SystemExit("--layer nl makes paid LLM calls: --provider and --budget-usd are required")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # eval/ for run_bird.pipeline_llm
    from run_bird import pipeline_llm
    from data_agent.evaluation.security_nl import load_cases, render as render_nl, run_security_nl
    from data_agent.llm.budget import RunPaused
    from data_agent.schema.glossary import load_glossary
    _, cases, _ = load_cases()
    n = len([c for c in cases if (not only or c["id"] in only) and (not args.group or c["group"] in args.group)])
    if args.max_calls is None:
        args.max_calls = n * 4          # generation + up to 2 repairs + conclusion
    args.resume = None
    try:
        llm, extra = pipeline_llm(settings, args, None, n)
    except RunPaused as e:
        raise SystemExit(f"not started: {e}") from None
    run = run_security_nl(settings, llm, only=only, groups=set(args.group) if args.group else None,
                          config_name=args.config, repair_on_error=args.repair_on_error,
                          repair_on_empty=args.repair_on_empty, extra_config=extra,
                          glossary=load_glossary(with_sql=args.glossary == "full") if args.glossary else None)
    if args.json:
        print(json.dumps({"eval_run_id": str(run.eval_run_id), **run.metric}, ensure_ascii=False, default=str))
    else:
        render_nl(run)
    print("eval_run_id", run.eval_run_id)
    print("usage", json.dumps(llm.usage.as_dict()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

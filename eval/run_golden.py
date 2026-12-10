"""Run the signed Olist golden questions through the pipeline with the real LLM.

    python eval/run_golden.py                                   # stage 1 way: LLM_PROVIDER from .env, no budget
    python eval/run_golden.py --only g01_monthly_orders_2017
    python eval/run_golden.py --provider deepseek --thinking off --budget-usd 0.02 --offpeak-only --config A
    python eval/run_golden.py --provider deepseek --thinking off --budget-usd 0.03 --offpeak-only \
        --repair-on-error --repair-on-empty --config D-all --compare-to <A eval_run_id>

With --provider the client is the one eval/run_bird.py uses (native Gemini API or DeepSeek), wrapped in the
budget guard (--budget-usd required; --offpeak-only pauses before a peak-hour call, and the run then stops:
golden runs have no --resume, rerun them whole). Results go to meta.eval_run(kind='olist_golden') and
meta.eval_item. Unsigned drafts are never run here.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from data_agent.config import load_settings
from data_agent.evaluation.golden import render, run_golden
from data_agent.llm.client import OpenAICompatClient


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--config", default="stage1", help="config_name recorded in eval_run")
    ap.add_argument("--provider", choices=("gemini", "deepseek"),
                    help="budgeted client as in eval/run_bird.py (default: the stage 1 client from .env)")
    ap.add_argument("--model")
    ap.add_argument("--thinking")
    ap.add_argument("--budget-usd", type=float)
    ap.add_argument("--max-calls", type=int)
    ap.add_argument("--offpeak-only", action="store_true")
    ap.add_argument("--repair-on-error", action="store_true", help="self-repair after errors (D-err)")
    ap.add_argument("--repair-on-empty", action="store_true", help="self-repair after empty results (with "
                                                                    "--repair-on-error: D-all)")
    ap.add_argument("--compare-to", help="base eval_run_id: write a paired comparison report when done")
    args = ap.parse_args(argv)
    settings = load_settings()
    extra = {}
    if args.provider:
        if args.budget_usd is None or args.budget_usd <= 0:
            raise SystemExit("--provider makes paid LLM calls: --budget-usd is required")
        from run_bird import pipeline_llm   # eval/ is on sys.path when this script runs
        from data_agent.llm.budget import RunPaused
        from data_agent.evaluation.golden import load_items
        items, _ = load_items()
        n = len([it for it in items if not args.only or it["id"] in args.only])
        args.resume = None
        try:
            llm, extra = pipeline_llm(settings, args, None, n)
        except RunPaused as e:
            raise SystemExit(f"not started: {e}") from None
    else:
        llm = OpenAICompatClient(settings)
    run = run_golden(settings, llm, only=set(args.only) if args.only else None, config_name=args.config,
                     repair_on_error=args.repair_on_error, repair_on_empty=args.repair_on_empty, extra_config=extra)
    render(run)
    if args.provider:
        print("usage", llm.usage.as_dict())
    if args.compare_to:
        import uuid
        from data_agent.bird.compare import GuardMismatch, write_report
        from data_agent.bird.store import MetaStore
        with MetaStore(settings) as store:
            try:
                path, r = write_report(store, uuid.UUID(args.compare_to), run.eval_run_id,
                                       out_dir=Path(__file__).resolve().parent / "olist" / "reports")
            except GuardMismatch as e:
                raise SystemExit(f"not compared: {e}") from None
        print(f"paired report {path}: new-only {len(r['new_right_base_wrong'])}, "
              f"base-only {len(r['new_wrong_base_right'])}, McNemar p = {r['mcnemar_exact_p']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

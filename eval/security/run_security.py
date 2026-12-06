"""Run the SQL-layer security set and record it in meta.eval_run / meta.eval_item.

    python eval/security/run_security.py --layer sql             # guard + database layers
    python eval/security/run_security.py --layer sql --no-guard  # database layers only (defense in depth)
"""
from __future__ import annotations

import argparse
import json
import sys

from data_agent.config import load_settings
from data_agent.evaluation.security import render, run_security


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", choices=["sql"], required=True, help="sql: SQL-layer cases (nl comes in stage 3)")
    ap.add_argument("--no-guard", action="store_true", help="bypass the AST guard to measure layers 2 and 3")
    ap.add_argument("--only", nargs="*", help="case ids to run (default: all)")
    ap.add_argument("--json", action="store_true", help="print the metric JSON instead of tables")
    args = ap.parse_args(argv)
    run = run_security(load_settings(), guarded=not args.no_guard, only=set(args.only) if args.only else None)
    if args.json:
        print(json.dumps({"eval_run_id": str(run.eval_run_id), **run.metric}, ensure_ascii=False))
    else:
        render(run)
    if run.metric.get("mismatches") or run.trace_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

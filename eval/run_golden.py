"""Run the signed Olist golden questions through the pipeline with the real LLM (LLM_PROVIDER and its keys in .env).

    python eval/run_golden.py              # all signed items (eval/olist_golden.yaml)
    python eval/run_golden.py --only g01_monthly_orders_2017

Results go to meta.eval_run(kind='olist_golden') and meta.eval_item. Unsigned drafts are never run here.
"""
from __future__ import annotations

import argparse
import sys

from data_agent.config import load_settings
from data_agent.evaluation.golden import render, run_golden
from data_agent.llm.client import OpenAICompatClient


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args(argv)
    settings = load_settings()
    run = run_golden(settings, OpenAICompatClient(settings), only=set(args.only) if args.only else None)
    render(run)
    return 0


if __name__ == "__main__":
    sys.exit(main())

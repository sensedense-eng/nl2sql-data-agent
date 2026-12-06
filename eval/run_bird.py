"""BIRD mini-dev evaluation (stage 2, task T6). Needs the local import (scripts/setup_bird.ps1).

    python eval/run_bird.py --mode selfcheck-raw   --subset full     # self-check 1
    python eval/run_bird.py --mode selfcheck-guard --subset full     # self-check 2
    python eval/run_bird.py --mode selfcheck-raw   --subset ids:3,21
    python eval/run_bird.py --mode selfcheck-raw   --subset full --resume <eval_run_id>

Results: meta.eval_run (kind bird_selfcheck_raw / bird_selfcheck_guard / bird_ex) and one meta.eval_item
per item, written as soon as it is scored. The pipeline mode (real LLM calls) is not run from here yet:
it waits for the quota decision (stage2_plan Q7).
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid

from data_agent.bird.data import load_items, tables_by_db
from data_agent.bird.run_ex import MODES, guard_predictor, raw_predictor, run
from data_agent.bird.store import MetaStore
from data_agent.bird.subset import SEED, SMOKE_PATH, read_ids
from data_agent.bird.lock import load_lock
from data_agent.bird.policy import EVAL_LIMIT, TIMEOUT_MS
from data_agent.config import load_settings
from data_agent.db.executor import Executor


def select(items, subset: str):  # type: ignore[no-untyped-def]
    if subset == "full":
        return items, {"subset": "full"}
    if subset == "smoke":
        ids = set(read_ids())
        return [it for it in items if it.question_id in ids], {"subset": "smoke", "seed": SEED,
                                                                 "file": SMOKE_PATH.name}
    if subset.startswith("ids:"):
        ids = {int(x) for x in subset[4:].split(",") if x.strip()}
        chosen = [it for it in items if it.question_id in ids]
        if len(chosen) != len(ids):
            raise SystemExit(f"unknown ids: {sorted(ids - {it.question_id for it in chosen})}")
        return chosen, {"subset": "ids", "ids": sorted(ids)}
    raise SystemExit(f"--subset must be full, smoke or ids:..., not {subset!r}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=sorted(MODES))
    ap.add_argument("--subset", default="smoke")
    ap.add_argument("--config", default=None)
    ap.add_argument("--resume", type=uuid.UUID)
    args = ap.parse_args(argv)
    if args.mode == "pipeline":
        raise SystemExit("pipeline mode makes real LLM calls: waiting for the quota decision (stage2_plan Q7)")

    settings = load_settings()
    lock = load_lock()
    items, sha = load_items(lock)
    chosen, spec = select(items, args.subset)
    predictor = raw_predictor if args.mode == "selfcheck-raw" else guard_predictor(tables_by_db(lock))
    config = {"timeout_ms_each": 30_000, "gold_limit": None, "pred_limit": None if args.mode == "selfcheck-raw"
              else 100_000, "account": "bird_ro", "search_path": "bird"}

    def progress(k: int, n: int, rec: dict) -> None:  # type: ignore[type-arg]
        x = rec["detail"]
        if x["outcome"] != "ok" or not x["ex_official"] or k % 50 == 0:
            print(f"[{k}/{n}] item {rec['item_id']} {rec['db_id']}: {x['outcome']} ex={int(x['ex_official'])} "
                  f"gold {x['gold_ms']} ms" + (f" rule {rec['rule_id']}" if rec["rule_id"] else ""), flush=True)

    with MetaStore(settings) as store, Executor.for_bird(settings, max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS) as ex:
        if args.resume and store.kind(args.resume) != MODES[args.mode]:
            raise SystemExit(f"eval_run {args.resume} is not a {MODES[args.mode]} run")
        rid, metric = run(chosen, args.mode, ex, predictor, store, config_name=args.config or args.mode,
                          config=config, subset_spec=spec, dataset=lock["questions"], sha=sha,
                          resume=args.resume, progress=progress)
    print(f"eval_run_id {rid}")
    print(json.dumps({k: v for k, v in metric.items() if k not in ("definitions", "by_db")}, ensure_ascii=False,
                     indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

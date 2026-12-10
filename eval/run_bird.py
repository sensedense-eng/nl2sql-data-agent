"""BIRD mini-dev evaluation (stage 2, task T6). Needs the local import (scripts/setup_bird.ps1).

    python eval/run_bird.py --mode selfcheck-raw   --subset full     # self-check 1
    python eval/run_bird.py --mode selfcheck-guard --subset full     # self-check 2
    python eval/run_bird.py --mode selfcheck-raw   --subset ids:3,21
    python eval/run_bird.py --mode selfcheck-raw   --subset holdout   # full minus smoke (450, D20)
    python eval/run_bird.py --mode selfcheck-raw   --subset full --resume <eval_run_id>
    python eval/run_bird.py --mode pipeline --config A --subset smoke --budget-usd 3   # real LLM calls

Results: meta.eval_run (kind bird_selfcheck_raw / bird_selfcheck_guard / bird_ex) and one meta.eval_item
per item, written as soon as it is scored.

Pipeline mode (decision S2-16): --provider gemini (default): the native API (thinking tokens are reported
and billed), model GEMINI_MODEL or --model. --provider deepseek (decision S2-20): the OpenAI-compatible API,
model DEEPSEEK_MODEL or --model; usage.completion_tokens includes reasoning_tokens, cache hits are
prompt_cache_hit_tokens, peak / off-peak prices by call time. Thinking level: --thinking, else LLM_THINKING
for the provider named in LLM_PROVIDER, else the provider's lowest level. Every call is charged at
config/llm_prices.yaml; the run stops before a call that could cross --budget-usd or --max-calls and can be
resumed with --resume (the spend so far carries over, the limits apply to the whole eval_run).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid

from data_agent.bird.data import load_items, tables_by_db
from data_agent.bird import catalog
from data_agent.bird.compare import GuardMismatch, write_report
from data_agent.bird.run_ex import (MODES, bird_pipelines, guard_predictor, pipeline_predictor, raw_predictor,
                                   run)
from data_agent.llm.budget import BudgetedLLM, RunPaused, Usage, load_prices, price_for
from data_agent.llm.client import OpenAICompatClient
from data_agent.llm.gemini_native import GeminiNativeClient
from data_agent.trace.recorder import TraceRecorder
from data_agent.bird.store import MetaStore
from data_agent.bird.subset import SEED, SMOKE_PATH, read_ids
from data_agent.bird.lock import load_lock
from data_agent.bird.policy import EVAL_LIMIT, TIMEOUT_MS
from data_agent.config import PROVIDERS, load_settings
from data_agent.db.executor import Executor


def select(items, subset: str):  # type: ignore[no-untyped-def]
    if subset == "full":
        return items, {"subset": "full"}
    if subset == "smoke":
        ids = set(read_ids())
        return [it for it in items if it.question_id in ids], {"subset": "smoke", "seed": SEED,
                                                                 "file": SMOKE_PATH.name}
    if subset == "holdout":   # D20: the 450 items outside smoke, the headline set
        ids = set(read_ids())
        chosen = [it for it in items if it.question_id not in ids]
        if len(chosen) != len(items) - len(ids):
            raise SystemExit("smoke ids not all in the item list: holdout would be wrong")
        return chosen, {"subset": "holdout", "excludes": "smoke", "seed": SEED, "file": SMOKE_PATH.name}
    if subset.startswith("ids:"):
        ids = {int(x) for x in subset[4:].split(",") if x.strip()}
        chosen = [it for it in items if it.question_id in ids]
        if len(chosen) != len(ids):
            raise SystemExit(f"unknown ids: {sorted(ids - {it.question_id for it in chosen})}")
        return chosen, {"subset": "ids", "ids": sorted(ids)}
    raise SystemExit(f"--subset must be full, smoke, holdout or ids:..., not {subset!r}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=sorted(MODES))
    ap.add_argument("--subset", default="smoke")
    ap.add_argument("--config", default=None)
    ap.add_argument("--resume", type=uuid.UUID)
    ap.add_argument("--budget-usd", type=float, help="pipeline: dollar limit for the whole eval_run (required)")
    ap.add_argument("--max-calls", type=int, help="pipeline: call limit for the whole eval_run "
                                                   "(default: number of items)")
    ap.add_argument("--provider", default="gemini", choices=("gemini", "deepseek"), help="pipeline: LLM provider")
    ap.add_argument("--model", help="pipeline: model id (default <PROVIDER>_MODEL)")
    ap.add_argument("--prompt", default="ours", choices=("ours", "official"),
                    help="pipeline: bird-gen-v1 (ours) or the official baseline template (Q6)")
    ap.add_argument("--value-hints", action="store_true",
                    help="pipeline: configuration A+V, column value hints from data/bird/values/ (stage 3)")
    ap.add_argument("--schema-retrieval", action="store_true",
                    help="pipeline: T7 experiment, BM25 picks the tables shown in the prompt (schema.retriever)")
    ap.add_argument("--fewshot", action="store_true",
                    help="pipeline: configuration +F, 3 BIRD train examples by BM25 (data/bird/train/fewshot_pool.jsonl)")
    ap.add_argument("--repair-on-error", action="store_true",
                    help="pipeline: configuration D-err, self-repair after an execution error, timeout or repairable "
                         "guard rejection (at most 2 repairs; agent.repair)")
    ap.add_argument("--repair-on-empty", action="store_true",
                    help="pipeline: also repair empty results (D-all; evaluated on Olist only, S3-15)")
    ap.add_argument("--offpeak-only", action="store_true",
                    help="pipeline: pause before any call in a peak-price window (DeepSeek); resume later")
    ap.add_argument("--thinking", help="pipeline: thinking level (gemini: minimal..xhigh; deepseek: off/low/high/max)")
    ap.add_argument("--compare-to", type=uuid.UUID, help="base eval_run_id: write a paired comparison report "
                                                          "(eval/bird/reports/) when the run completes")
    args = ap.parse_args(argv)
    if args.value_hints and (args.mode != "pipeline" or args.prompt == "official"):
        raise SystemExit("--value-hints needs --mode pipeline with --prompt ours (the official template is fixed)")
    if args.schema_retrieval and (args.mode != "pipeline" or args.prompt == "official"):
        raise SystemExit("--schema-retrieval needs --mode pipeline with --prompt ours")
    if args.fewshot and (args.mode != "pipeline" or args.prompt == "official"):
        raise SystemExit("--fewshot needs --mode pipeline with --prompt ours (the official template is fixed)")
    if (args.repair_on_error or args.repair_on_empty) and (args.mode != "pipeline" or args.prompt == "official"):
        raise SystemExit("--repair-* needs --mode pipeline with --prompt ours")
    if args.mode == "pipeline" and (args.budget_usd is None or args.budget_usd <= 0):
        raise SystemExit("pipeline mode makes paid LLM calls: --budget-usd is required")

    settings = load_settings()
    lock = load_lock()
    items, sha = load_items(lock)
    chosen, spec = select(items, args.subset)
    tables = tables_by_db(lock)
    config = {"timeout_ms_each": 30_000, "gold_limit": None, "pred_limit": None if args.mode == "selfcheck-raw"
              else 100_000, "account": "bird_ro", "search_path": "bird"}
    llm = None

    def progress(k: int, n: int, rec: dict) -> None:  # type: ignore[type-arg]
        x = rec["detail"]
        if "llm" in x:
            u = x["llm"]
            print(f"[{k}/{n}] item {rec['item_id']} {rec['db_id']}: {x['outcome']} ex={int(x['ex_official'])} "
                  f"in {u['prompt_tokens']} out {u['output_tokens']} think {u['thoughts_tokens']} "
                  f"${(u['cost_usd'] or 0):.4f}" + (f" rule {rec['rule_id']}" if rec["rule_id"] else ""), flush=True)
        elif x["outcome"] != "ok" or not x["ex_official"] or k % 50 == 0:
            print(f"[{k}/{n}] item {rec['item_id']} {rec['db_id']}: {x['outcome']} ex={int(x['ex_official'])} "
                  f"gold {x['gold_ms']} ms" + (f" rule {rec['rule_id']}" if rec["rule_id"] else ""), flush=True)

    with MetaStore(settings) as store, Executor.for_bird(settings, max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS) as ex:
        if args.resume and store.kind(args.resume) != MODES[args.mode]:
            raise SystemExit(f"eval_run {args.resume} is not a {MODES[args.mode]} run")
        if args.mode == "selfcheck-raw":
            predictor = raw_predictor
        elif args.mode == "selfcheck-guard":
            predictor = guard_predictor(tables)
        else:
            try:
                llm, extra = pipeline_llm(settings, args, store, len(chosen))
            except RunPaused as e:      # e.g. --offpeak-only during peak hours: nothing started
                raise SystemExit(f"not started: {e}") from None
            config.update(extra)
            prompts_for = None
            if args.prompt == "official":
                from data_agent.bird import official_prompt
                template, schemas = official_prompt.load_official(lock)
                prompts_for = lambda db: official_prompt.prompt_set(template, schemas, db)  # noqa: E731
                config["official_prompt"] = {"template_sha256": official_prompt.TEMPLATE_SHA256,
                                             "schema_sha256": official_prompt.SCHEMA_SHA256_POSTGRESQL,
                                             "check_script_sha256": official_prompt.SCRIPT_SHA256,
                                             "extraction": "last ```sql block"}
            catalogs = {db: catalog.load(db, tables[db]) for db in sorted({it.db_id for it in chosen})}
            config["semantic_sha256"] = {db: hashlib.sha256(catalog.path_for(db).read_bytes()).hexdigest()[:16]
                                         for db in catalogs}
            hints_for = None
            if args.value_hints:
                from data_agent.bird import value_index
                hints = {db: value_index.load_hints(db, catalogs[db], lock) for db in catalogs}
                hints_for = hints.__getitem__
                config["value_hints"] = {"version": next(iter(hints.values())).config()["version"],
                                         "params": next(iter(hints.values())).params,
                                         "index_sha256": {db: h.index.header["file_sha256"][:16]
                                                          for db, h in hints.items()}}
            fewshot = None
            if args.fewshot:
                from data_agent.bird.fewshot import load_fewshot
                fewshot = load_fewshot({it.db_id for it in items})   # every evaluation database is forbidden
                config["fewshot"] = fewshot.config()
            if args.schema_retrieval:
                from data_agent.schema.retriever import PARAMS as RPARAMS, VERSION as RVERSION
                config["retrieval"] = {"version": RVERSION, "params": RPARAMS}
            # A runs carry no "value_hints" / "fewshot" key, as before stage 3, so their --resume still matches
            repair = args.repair_on_error or args.repair_on_empty
            if repair:
                from data_agent.agent import repair as rp
                config["repair"] = {"version": rp.VERSION, "max_repairs": rp.MAX_REPAIRS,
                                    "on_error": args.repair_on_error, "on_empty": args.repair_on_empty}
            pipes = bird_pipelines(settings, llm, TraceRecorder(settings), ex, tables, catalogs, prompts_for,
                                   hints_for, fewshot, args.repair_on_error, args.repair_on_empty,
                                   args.schema_retrieval)
            config.update({k: v for k, v in next(iter(pipes.values())).config_snapshot().items()
                           if k in ("prompt_version", "llm_provider", "llm_model", "thinking", "temperature")})
            predictor = pipeline_predictor(pipes)
        if args.resume and llm:
            mismatch = resume_mismatch(store.config(args.resume) or {}, config)
            if mismatch:
                raise SystemExit(f"--resume with different settings, refused: {mismatch}")
        rid, metric = run(chosen, args.mode, ex, predictor, store, config_name=args.config or args.mode,
                          config=config, subset_spec=spec, dataset=lock["questions"], sha=sha,
                          resume=args.resume, progress=progress,
                          usage=(lambda: {**llm.usage.as_dict(), "budget_usd": llm.budget_usd,
                                          "max_calls": llm.max_calls}) if llm else None)
        if args.compare_to and "paused" not in metric:
            try:
                path, r = write_report(store, args.compare_to, rid)
            except GuardMismatch as e:   # the run itself is stored; only the comparison is refused
                raise SystemExit(f"eval_run {rid} stored, but not compared with {args.compare_to}: {e}") from None
            print(f"paired report {path.relative_to(path.parents[3])}: new-only {len(r['new_right_base_wrong'])}, "
                  f"base-only {len(r['new_wrong_base_right'])}, McNemar p = {r['mcnemar_exact_p']}")
    print(f"eval_run_id {rid}")
    if llm:
        print("usage", json.dumps(llm.usage.as_dict()))
    print(json.dumps({k: v for k, v in metric.items() if k not in ("definitions", "by_db")}, ensure_ascii=False,
                     indent=1))
    return 0


RESUME_KEYS = ("llm_client", "llm_model", "thinking", "prompt_version", "official_prompt", "offpeak_only",
               "value_hints", "fewshot", "repair", "retrieval")


def resume_mismatch(stored: dict, now: dict) -> dict:
    """Settings that must not change when a paused pipeline run is resumed: key -> (stored, now)."""
    return {k: (stored.get(k), now.get(k)) for k in RESUME_KEYS if stored.get(k) != now.get(k)}


def pipeline_llm(settings, args, store, n_items):  # type: ignore[no-untyped-def]
    """The provider's client wrapped in the budget guard; on --resume the spend so far carries over."""
    if args.provider == "gemini":
        client, kind = GeminiNativeClient(settings, model=args.model), "gemini-native"
    else:
        client, kind = OpenAICompatClient(settings, provider=args.provider, timeout_s=300.0), "openai-compat"
        if args.model:
            client.model = args.model
    if args.thinking:
        if args.thinking not in PROVIDERS[args.provider].thinking_levels:
            raise SystemExit(f"--thinking for {args.provider}: one of {PROVIDERS[args.provider].thinking_levels}")
        client.thinking = args.thinking
    prices = load_prices()
    price = price_for(client.model, prices=prices)
    row_read_on = next((r.get("read_on") for r in prices["models"][client.model] if r.get("read_on")), None)
    prior = Usage()
    if args.resume:
        stored = store.usage(args.resume)
        if stored:
            prior = Usage.from_dict(stored)
        else:   # the run stopped without writing eval_run.usage (crash): rebuild it from the stored items
            for r in store.done(args.resume):
                u = (r["detail"] or {}).get("llm") or {}
                if u.get("cost_usd") is not None:
                    prior.calls += 1
                    prior.prompt_tokens += u.get("prompt_tokens") or 0
                    prior.output_tokens += u.get("output_tokens") or 0
                    prior.thoughts_tokens += u.get("thoughts_tokens") or 0
                    prior.cached_tokens += u.get("cached_tokens") or 0
                    prior.cost_usd += u["cost_usd"]
                    prior.max_call_usd = max(prior.max_call_usd, u["cost_usd"])
    # a repair configuration may make up to 1 + MAX_REPAIRS calls per item
    from data_agent.agent.repair import MAX_REPAIRS
    calls_per_item = 1 + (MAX_REPAIRS if (getattr(args, "repair_on_error", False)
                                          or getattr(args, "repair_on_empty", False)) else 0)
    llm = BudgetedLLM(client, price, args.budget_usd, args.max_calls or n_items * calls_per_item, prior,
                      offpeak_only=args.offpeak_only)
    llm.check()   # refuse to start when the carried-over spend already reaches a limit
    extra = {"llm_client": kind, "llm_model": client.model, "thinking": client.thinking,
             "price_per_mtok": price.as_dict(), "prices_read_on": row_read_on or prices["read_on"],
             "budget_usd": args.budget_usd, "max_calls": llm.max_calls, "offpeak_only": args.offpeak_only}
    return llm, extra


if __name__ == "__main__":
    sys.exit(main())

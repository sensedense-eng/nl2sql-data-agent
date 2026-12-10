"""BIRD evaluation runner (task T6): self-check 1, self-check 2 and the pipeline, one item at a time.

Modes (decision log S2-*; stage2_plan T6, T9):
- selfcheck-raw   (kind bird_selfcheck_raw): pred = the gold SQL executed again, raw. Shows which gold
                  SQL fails or is non-deterministic on our PostgreSQL import; expected EX 100% once gold
                  failures are excluded.
- selfcheck-guard (kind bird_selfcheck_guard): pred = the gold SQL through the guard with the item's BIRD
                  policy, then executed (LIMIT 100000). Counts gold blocked by the guard (rule ids) and
                  checks the guard's rewrite leaves the result unchanged.
- pipeline        (kind bird_ex): pred = the agent pipeline in BIRD mode (generation -> guard -> execute).

Per item: gold runs once, raw, as bird_ro (statement_timeout 30 s, no LIMIT); pred runs with its own 30 s
(decision S2-10; the official rule is 30 s for both together, quantified in the metric as
"over_combined_30s"). Every item is written to meta.eval_item as soon as it is scored, so a run can be
resumed: --resume skips the items already stored and recomputes the metric from all stored items.
"""
from __future__ import annotations

import time
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Protocol, Sequence

from data_agent.bird.data import BirdItem
from data_agent.bird.ex import GOLD_FAILURES, Score, score
from data_agent.bird.policy import EVAL_LIMIT, GOLD_MAX_ROWS, TIMEOUT_MS, bird_policy
from data_agent.db.executor import ExecResult
from data_agent.sql import guard

if TYPE_CHECKING:
    from data_agent.agent.pipeline import Pipeline

MODES = {"selfcheck-raw": "bird_selfcheck_raw", "selfcheck-guard": "bird_selfcheck_guard",
         "pipeline": "bird_ex"}


class Runner(Protocol):
    def run(self, query: str, *, max_rows: int | None = None, timeout_ms: int | None = None) -> ExecResult: ...


@dataclass
class Prediction:
    sql: str | None                       # what the predictor produced (None: nothing usable)
    result: ExecResult | None             # None: not executed (blocked)
    executed_sql: str | None = None       # after guard rewrites
    blocked_by: str | None = None         # guard / generation
    rule_id: str | None = None
    message: str = ""
    rewrites: list[str] = field(default_factory=list)
    attempts: int = 1
    tokens: int | None = None             # prompt + output + thinking
    run_id: uuid.UUID | None = None
    usage: dict[str, Any] | None = None   # per-call tokens and cost (pipeline mode)
    repairs: list[dict[str, Any]] | None = None   # self-repair records (+R), None when repair is off


Predictor = Callable[[BirdItem, Runner, uuid.UUID], Prediction]


def limit_filled(rewrites: Sequence[str], r: ExecResult) -> ExecResult:
    """The guard added or lowered the LIMIT and the result filled it: rows may be missing, so the
    prediction counts as truncated (decision S2-11)."""
    if r.ok and not r.truncated and r.row_count >= EVAL_LIMIT and any(w.startswith("G10:") for w in rewrites):
        return replace(r, truncated=True)
    return r


def raw_predictor(item: BirdItem, ex: Runner, eval_run_id: uuid.UUID) -> Prediction:
    r = ex.run(item.gold_sql, max_rows=GOLD_MAX_ROWS, timeout_ms=TIMEOUT_MS)
    return Prediction(item.gold_sql, r, executed_sql=item.gold_sql)


def guard_predictor(tables_by_db: dict[str, tuple[str, ...]]) -> Predictor:
    def predict(item: BirdItem, ex: Runner, eval_run_id: uuid.UUID) -> Prediction:
        g = guard.check(item.gold_sql, bird_policy(item.db_id, tables_by_db))
        if not g.ok:
            return Prediction(item.gold_sql, None, blocked_by="guard", rule_id=g.rule_id,
                              message=f"{g.category}: {g.message}")
        r = limit_filled(g.rewrites, ex.run(g.sql or "", max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS))
        return Prediction(item.gold_sql, r, executed_sql=g.sql, rewrites=list(g.rewrites))
    return predict


def pipeline_predictor(pipelines: dict[str, "Pipeline"]) -> Predictor:
    """The agent pipeline in BIRD mode, one Pipeline per db_id (see bird_pipelines)."""
    from data_agent.agent.pipeline import REJECTED

    def predict(item: BirdItem, ex: Runner, eval_run_id: uuid.UUID) -> Prediction:
        res = pipelines[item.db_id].ask(item.question, "bird", eval_run_id=eval_run_id, evidence=item.evidence)
        tokens = (None if res.prompt_tokens is None and res.completion_tokens is None
                  else (res.prompt_tokens or 0) + (res.completion_tokens or 0) + (res.reasoning_tokens or 0))
        usage = {"prompt_tokens": res.prompt_tokens, "output_tokens": res.completion_tokens,
                 "thoughts_tokens": res.reasoning_tokens, "cached_tokens": res.cached_tokens,
                 "cost_usd": res.cost_usd, "model": res.llm_model}
        common = {"tokens": tokens, "run_id": res.run_id, "rewrites": list(res.rewrites), "usage": usage,
                  "attempts": res.attempts, "repairs": res.repairs if pipelines[item.db_id].repair_on_error
                  or pipelines[item.db_id].repair_on_empty else None}
        if res.generated_sql is None:
            return Prediction(None, None, blocked_by="generation", rule_id=res.error_code, message=res.message,
                              **common)
        if res.status == REJECTED:
            return Prediction(res.generated_sql, None, blocked_by="guard", rule_id=res.error_code,
                              message=res.message, **common)
        r = res.execution
        if r is not None:
            r = limit_filled(res.rewrites, r)
        return Prediction(res.generated_sql, r, executed_sql=res.executed_sql, **common)
    return predict


def bird_pipelines(settings: Any, llm: Any, recorder: Any, executor: Any, tables_by_db: dict[str, tuple[str, ...]],
                   catalogs: dict[str, Any], prompts_for: Callable[[str], Any] | None = None,
                   hints_for: Callable[[str], Any] | None = None, fewshot: Any | None = None,
                   repair_on_error: bool = False, repair_on_empty: bool = False,
                   retrieval: bool = False) -> dict[str, "Pipeline"]:
    """One Pipeline per database: its catalog (English CREATE TABLE text), its guard policy, the shared
    bird_ro executor, the English prompt set and, for configuration A+V, its column value hints."""
    from data_agent.agent.pipeline import Pipeline
    from data_agent.schema.retriever import SchemaRetriever
    from data_agent.sql.generator import BIRD

    return {db: Pipeline(settings, catalogs[db], llm=llm, recorder=recorder, source="eval",
                         policy=bird_policy(db, tables_by_db), executor=executor,
                         prompts=prompts_for(db) if prompts_for else BIRD,
                         value_hints=hints_for(db) if hints_for else None, fewshot=fewshot,
                         repair_on_error=repair_on_error, repair_on_empty=repair_on_empty,
                         schema_retriever=SchemaRetriever(catalogs[db]) if retrieval else None)
            for db in sorted(catalogs)}


def identical(a: Sequence[Sequence[Any]], b: Sequence[Sequence[Any]]) -> bool:
    """Same rows with the same multiplicities, on raw values (order ignored)."""
    try:
        return Counter(map(tuple, a)) == Counter(map(tuple, b))
    except TypeError:
        return sorted(map(repr, a)) == sorted(map(repr, b))


def _status(r: ExecResult | None, rejected: str = "rejected") -> str:
    if r is None:
        return rejected
    if not r.ok:
        return "timeout" if r.error_class == "timeout" else "error"
    return "truncated" if r.truncated else "ok"


def score_item(item: BirdItem, gold: ExecResult, pred: Prediction, latency_ms: int) -> dict[str, Any]:
    """One eval_item record (columns + detail)."""
    s: Score = score(gold, pred.result)
    r = pred.result
    detail: dict[str, Any] = {
        "outcome": s.outcome, "ex_official": s.ex_official, "ex_set": s.ex_set, "ex_multiset": s.ex_multiset,
        "gold_ms": gold.duration_ms, "gold_rows": gold.row_count if gold.ok else None,
        "gold_error": None if gold.ok else f"{gold.error_class} {gold.sqlstate}: {gold.error_message}",
        "pred_ms": r.duration_ms if r else None, "pred_rows": r.row_count if r and r.ok else None,
        "pred_error": (f"{r.error_class} {r.sqlstate}: {r.error_message}" if r and not r.ok else
                       (pred.message or None)),
        "rewrites": pred.rewrites,
    }
    if pred.usage is not None:
        detail["llm"] = pred.usage
    if pred.repairs is not None:
        detail["repair"] = pred.repairs
    if pred.executed_sql and pred.executed_sql != pred.sql:
        detail["executed_sql"] = pred.executed_sql
    if gold.ok and r is not None and r.ok:
        detail["identical"] = identical(gold.rows, r.rows)
    return {
        "item_id": item.item_id, "db_id": item.db_id, "difficulty": item.difficulty, "question": item.question,
        "gold_sql": item.gold_sql, "pred_sql": pred.sql, "gold_status": _status(gold),
        "pred_status": _status(r, "blocked" if pred.blocked_by != "guard" else "rejected"),
        "correct": s.ex_official, "truncated": bool(r and r.truncated), "blocked_by": pred.blocked_by,
        "rule_id": pred.rule_id, "attempts": pred.attempts, "latency_ms": latency_ms, "tokens": pred.tokens,
        "run_id": pred.run_id, "detail": detail,
    }


def evaluate(item: BirdItem, ex: Runner, predictor: Predictor, eval_run_id: uuid.UUID) -> dict[str, Any]:
    t0 = time.perf_counter()
    gold = ex.run(item.gold_sql, max_rows=GOLD_MAX_ROWS, timeout_ms=TIMEOUT_MS)
    pred = predictor(item, ex, eval_run_id)
    return score_item(item, gold, pred, int((time.perf_counter() - t0) * 1000))


def _rate(c: int, n: int) -> float | None:
    return round(c / n, 4) if n else None


def summarize(records: Iterable[dict[str, Any]], mode: str) -> dict[str, Any]:
    recs = sorted(records, key=lambda r: int(r["item_id"]))
    n = len(recs)
    d = [r["detail"] for r in recs]
    correct = sum(x["ex_official"] for x in d)
    gold_failed = [(r, x) for r, x in zip(recs, d) if x["outcome"] in GOLD_FAILURES]
    kept = [x for x in d if x["outcome"] not in GOLD_FAILURES]

    def group(key: str) -> dict[str, dict[str, Any]]:
        g: dict[str, list[bool]] = defaultdict(list)
        for r, x in zip(recs, d):
            g[r[key]].append(x["ex_official"])
        return {k: {"n": len(v), "correct": sum(v), "ex_official": _rate(sum(v), len(v))} for k, v in sorted(g.items())}

    rejections: dict[str, list[str]] = defaultdict(list)
    for r in recs:
        if r["blocked_by"] == "guard":
            rejections[r["rule_id"] or "?"].append(r["item_id"])
    m: dict[str, Any] = {
        "mode": mode,
        "n": n,
        "definitions": {
            "ex_official": "set(pred) == set(gold) on raw driver values, as the official evaluator; gold "
                           "failures score 0 (headline)",
            "ex_official_excluding_gold_failures": "same, over items whose gold ran (secondary)",
            "ex_set / ex_multiset": "golden.normalize (floats to 6 decimals, booleans tagged), set / multiset",
            "over_combined_30s": "pred ok but gold_ms + pred_ms > 30000: would time out under the official "
                                 "combined 30 s rule (decision S2-10)",
        },
        "correct": correct,
        "ex_official": _rate(correct, n),
        "excluding_gold_failures": {"n": len(kept), "correct": sum(x["ex_official"] for x in kept),
                                    "ex_official": _rate(sum(x["ex_official"] for x in kept), len(kept))},
        "gold_failures": [{"item_id": r["item_id"], "db_id": r["db_id"], "outcome": x["outcome"],
                           "error": x["gold_error"]} for r, x in gold_failed],
        "ex_set": _rate(sum(x["ex_set"] for x in d), n),
        "ex_multiset": _rate(sum(x["ex_multiset"] for x in d), n),
        "by_difficulty": group("difficulty"),
        "by_db": group("db_id"),
        "outcomes": dict(Counter(x["outcome"] for x in d)),
        "guard_rejections": {k: sorted(v, key=int) for k, v in sorted(rejections.items())},
        "pred_truncated": [r["item_id"] for r, x in zip(recs, d) if x["outcome"] == "pred_truncated"],
        "over_combined_30s": [r["item_id"] for r, x in zip(recs, d)
                              if x["pred_ms"] is not None and x["outcome"] == "ok"
                              and x["gold_ms"] + x["pred_ms"] > TIMEOUT_MS],
        "gold_rows_max": max((x["gold_rows"] or 0 for x in d), default=0),
        "gold_rows_over_eval_limit": [r["item_id"] for r, x in zip(recs, d) if (x["gold_rows"] or 0) > EVAL_LIMIT],
        "gold_ms_max": max((x["gold_ms"] for x in d), default=0),
        "wrong": [r["item_id"] for r, x in zip(recs, d) if not x["ex_official"] and x["outcome"] not in GOLD_FAILURES],
    }
    if mode.startswith("selfcheck"):
        m["not_identical"] = [r["item_id"] for r, x in zip(recs, d) if x.get("identical") is False]
        m["excluded"] = sorted({r["item_id"] for r, x in gold_failed} | set(m["wrong"]), key=int)
    if mode == "selfcheck-guard":
        m["rewritten"] = sum(1 for x in d if x["rewrites"])
        m["rewrite_kinds"] = dict(Counter(w.split(":")[0] for x in d for w in x["rewrites"]))
    return m


class Store(Protocol):
    def start(self, kind: str, mode: str, config_name: str, config: dict[str, Any], subset_spec: dict[str, Any],
              dataset: str, sha: str, n_total: int) -> uuid.UUID: ...
    def done(self, eval_run_id: uuid.UUID) -> list[dict[str, Any]]: ...
    def write(self, eval_run_id: uuid.UUID, record: dict[str, Any]) -> None: ...
    def finish(self, eval_run_id: uuid.UUID, metric: dict[str, Any], usage: dict[str, Any] | None = None) -> None: ...


def run(items: Sequence[BirdItem], mode: str, ex: Runner, predictor: Predictor, store: Store, *,
        config_name: str, config: dict[str, Any], subset_spec: dict[str, Any], dataset: str, sha: str,
        resume: uuid.UUID | None = None, progress: Callable[[int, int, dict[str, Any]], None] | None = None,
        usage: Callable[[], dict[str, Any]] | None = None) -> tuple[uuid.UUID, dict[str, Any]]:
    """usage: returns the LLM spend so far (stored in eval_run.usage). A BudgetExceeded from the
    predictor stops the run before that item is scored: the stored items are the checkpoint, the metric
    gets a "paused" entry, and --resume continues."""
    from data_agent.llm.budget import RunPaused

    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    if resume is None:
        eval_run_id = store.start(MODES[mode], mode, config_name, config, subset_spec, dataset, sha, len(items))
        records: list[dict[str, Any]] = []
    else:
        eval_run_id = resume
        records = store.done(resume)
    seen = {r["item_id"] for r in records}
    todo = [it for it in items if it.item_id not in seen]
    paused: str | None = None
    for k, it in enumerate(todo, 1):
        try:
            rec = evaluate(it, ex, predictor, eval_run_id)
        except RunPaused as e:      # budget, call limit or provider quota
            paused = str(e)
            break
        store.write(eval_run_id, rec)
        records.append(rec)
        if progress:
            progress(len(seen) + k, len(items), rec)
    metric = summarize(records, mode)
    if paused:
        metric["paused"] = {"reason": paused, "done": len(records), "total": len(items)}
    store.finish(eval_run_id, metric, usage() if usage else None)
    return eval_run_id, metric


class MemoryStore:
    """For tests."""

    def __init__(self) -> None:
        self.runs: dict[uuid.UUID, dict[str, Any]] = {}

    def start(self, kind, mode, config_name, config, subset_spec, dataset, sha, n_total):  # type: ignore[no-untyped-def]
        rid = uuid.uuid4()
        self.runs[rid] = {"kind": kind, "items": [], "metric": None, "n_total": n_total}
        return rid

    def done(self, eval_run_id):  # type: ignore[no-untyped-def]
        return list(self.runs[eval_run_id]["items"])

    def write(self, eval_run_id, record):  # type: ignore[no-untyped-def]
        self.runs[eval_run_id]["items"].append(record)

    def finish(self, eval_run_id, metric, usage=None):  # type: ignore[no-untyped-def]
        self.runs[eval_run_id]["metric"] = metric
        self.runs[eval_run_id]["usage"] = usage

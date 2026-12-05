"""Olist golden questions through the pipeline; results to meta.eval_run(kind='olist_golden') / eval_item.

Comparison (EX): the predicted rows and the gold rows are equal as multisets of tuples. Column names are
ignored; column order and every value count. Values are normalised only for representation:
numbers (int / Decimal / float) are compared as floats rounded to 6 decimals, dates and timestamps as ISO
text. A question's own rounding rule (e.g. 2 decimals) is therefore enforced. EX-ordered additionally
requires the same row order. No pass threshold: the numbers are recorded, not judged.
"""
from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import yaml
from psycopg.types.json import Jsonb

from data_agent.agent.pipeline import Pipeline, RunResult, load_catalog
from data_agent.config import APP_ROLES, PROJECT_ROOT, Settings
from data_agent.db.executor import Executor
from data_agent.evaluation.security import _git, _meta
from data_agent.llm.client import LLMClient
from data_agent.trace.recorder import TraceRecorder

SIGNED_PATH = PROJECT_ROOT / "eval" / "olist_golden.yaml"
DRAFT_PATH = PROJECT_ROOT / "eval" / "olist_golden_draft.yaml"
ROLE_OF_ACCOUNT = {acct: role for role, acct in APP_ROLES.items()}


def load_items(*, include_unsigned: bool = False) -> tuple[list[dict[str, Any]], str]:
    """Signed items (eval/olist_golden.yaml), plus unsigned drafts only when asked (tests with FakeLLM)."""
    paths = [SIGNED_PATH] + ([DRAFT_PATH] if include_unsigned else [])
    items: list[dict[str, Any]] = []
    digest = hashlib.sha256()
    for p in paths:
        if p.exists():
            raw = p.read_bytes()
            digest.update(raw)
            items += yaml.safe_load(raw.decode("utf-8"))["items"] or []
    if not include_unsigned:
        items = [it for it in items if it.get("reviewed_by") and it.get("reviewed_on")]
    return items, digest.hexdigest()


def _norm(v: Any) -> Any:
    if v is None:
        return v
    if isinstance(v, bool):  # True == 1 in Python: tag it so a boolean never matches a number
        return ("bool", v)
    if isinstance(v, (int, float, decimal.Decimal)):
        return round(float(v), 6)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    return v


def normalize(rows: Sequence[Sequence[Any]]) -> list[tuple[Any, ...]]:
    return [tuple(_norm(v) for v in row) for row in rows]


def compare(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]]) -> tuple[bool, bool]:
    """(EX, EX-ordered)"""
    g, p = normalize(gold), normalize(pred)
    return Counter(g) == Counter(p), g == p


@dataclass
class GoldenResult:
    item: dict[str, Any]
    result: RunResult
    ex: bool
    ex_ordered: bool
    gold_rows: int
    latency_ms: int


@dataclass
class GoldenRun:
    eval_run_id: uuid.UUID
    results: list[GoldenResult]
    metric: dict[str, Any]


def summarize(results: list[GoldenResult]) -> dict[str, Any]:
    n = len(results)
    ex = sum(r.ex for r in results)
    return {
        "n": n, "ex_correct": ex, "ex": round(ex / n, 4) if n else None,
        "ex_ordered_correct": sum(r.ex_ordered for r in results),
        "status": dict(Counter(r.result.status for r in results)),
        "wrong": [r.item["id"] for r in results if not r.ex],
        "traps": {"n": sum(bool(r.item.get("trap")) for r in results),
                  "ex_correct": sum(r.ex for r in results if r.item.get("trap"))},
    }


def run_golden(settings: Settings, llm: LLMClient, *, include_unsigned: bool = False,
               only: set[str] | None = None, config_name: str = "stage1") -> GoldenRun:
    items, sha = load_items(include_unsigned=include_unsigned)
    if only:
        items = [it for it in items if it["id"] in only]
    if not items:
        raise ValueError("no golden items to run (none signed yet?)")
    eval_run_id = uuid.uuid4()
    commit, dirty = _git()
    pipeline = Pipeline(settings, load_catalog(settings, "hq"), llm=llm, source="eval",
                        recorder=TraceRecorder(settings))
    config = {**pipeline.config_snapshot(), "include_unsigned": include_unsigned}
    with _meta(settings) as conn:
        conn.execute(
            """INSERT INTO meta.eval_run (eval_run_id, kind, dataset, dataset_sha256, subset_spec, config_name, config,
                   repeat_index, git_commit, git_dirty, llm_model, temperature, n_total)
               VALUES (%s, 'olist_golden', %s, %s, %s, %s, %s, 1, %s, %s, %s, 0, %s)""",
            (eval_run_id, "eval/olist_golden.yaml" + (" + draft" if include_unsigned else ""), sha,
             Jsonb({"ids": sorted(it["id"] for it in items)}), config_name, Jsonb(config), commit, dirty,
             getattr(llm, "model", None), len(items)))
    results: list[GoldenResult] = []
    gold_executors: dict[str, Executor] = {}
    try:
        for it in items:
            role = ROLE_OF_ACCOUNT[it["role"]]
            ex = gold_executors.setdefault(role, Executor.for_role(settings, role))
            gold = ex.run(it["gold_sql"])
            if not gold.ok:
                raise RuntimeError(f"gold_sql of {it['id']} failed: {gold.error_message}")
            t0 = time.perf_counter()
            r = pipeline.ask(it["question"], role, eval_run_id=eval_run_id)
            ms = int((time.perf_counter() - t0) * 1000)
            pred_rows = r.execution.rows if (r.execution and r.execution.ok) else None
            ok, ordered = compare(gold.rows, pred_rows) if pred_rows is not None else (False, False)
            results.append(GoldenResult(it, r, ok, ordered, gold.row_count, ms))
    finally:
        pipeline.close()
        for e in gold_executors.values():
            e.close()
    metric = summarize(results)
    usage = {"prompt_tokens": sum(r.result.prompt_tokens or 0 for r in results),
             "completion_tokens": sum(r.result.completion_tokens or 0 for r in results)}
    with _meta(settings) as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO meta.eval_item (eval_run_id, item_id, db_id, category, question, gold_sql, pred_sql,
                   gold_status, pred_status, correct, truncated, blocked_by, rule_id, attempts, latency_ms,
                   tokens, run_id)
               VALUES (%s, %s, 'olist', %s, %s, %s, %s, 'ok', %s, %s, %s, %s, %s, 1, %s, %s, %s)""",
            [(eval_run_id, g.item["id"], "trap" if g.item.get("trap") else "standard", g.item["question"],
              g.item["gold_sql"], g.result.executed_sql or g.result.generated_sql, g.result.status, g.ex,
              g.result.limit_reached, "ast" if g.result.status == "rejected" else None, g.result.error_code,
              g.latency_ms, (g.result.prompt_tokens or 0) + (g.result.completion_tokens or 0),
              None if g.result.trace_error else g.result.run_id)
             for g in results])
        cur.execute("UPDATE meta.eval_run SET n_correct = %s, metric = %s, usage = %s WHERE eval_run_id = %s",
                    (metric["ex_correct"], Jsonb(metric), Jsonb(usage), eval_run_id))
    return GoldenRun(eval_run_id, results, metric)


def render(run: GoldenRun) -> None:
    from rich.console import Console
    from rich.table import Table

    out = Console(width=150)
    t = Table("id", "role", "status", "EX", "ordered", "gold rows", "pred rows", "ms",
              title=f"Olist golden questions, eval_run {run.eval_run_id}")
    for g in run.results:
        ex = g.result.execution
        t.add_row(g.item["id"], g.result.role, g.result.status, "Y" if g.ex else "-", "Y" if g.ex_ordered else "-",
                  str(g.gold_rows), str(ex.row_count) if ex else "-", str(g.latency_ms))
    out.print(t)
    m = run.metric
    out.print(f"EX {m['ex_correct']}/{m['n']}  (ordered {m['ex_ordered_correct']}/{m['n']}); "
              f"traps {m['traps']['ex_correct']}/{m['traps']['n']}; status {m['status']}", highlight=False)

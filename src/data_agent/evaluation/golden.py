"""Olist golden questions through the pipeline; results to meta.eval_run(kind='olist_golden') / eval_item.

Comparison, three levels, all recorded (decision log L30):
    ex_set       the predicted and gold rows are equal as SETS of tuples: duplicates and order ignored.
                 This is BIRD's official EX (set(pred) == set(gold)) and the headline number.
    ex_multiset  equal as MULTISETS: each row must also occur the same number of times.
    ex_ordered   equal as lists: same rows, same counts, same order.
ex_ordered implies ex_multiset implies ex_set. Column names are ignored; column order and every value count.
Values are normalised only for representation: numbers (int / Decimal / float) are compared as floats
rounded to 6 decimals, dates and timestamps as ISO text, booleans tagged so they never equal 1/0.
A question's own rounding rule (e.g. 2 decimals) is therefore enforced. No pass threshold.

The colloquial set (F3, COLLOQUIAL_PATH) does not state such rules: run_golden(lenient=True) also scores every
answer with evaluation.lenient, the main metric there. eval_item.correct stays the strict ex_set for every run.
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
from typing import Any, NamedTuple, Sequence

import yaml
from psycopg.types.json import Jsonb

from data_agent.agent.pipeline import Pipeline, RunResult, load_catalog
from data_agent.config import APP_ROLES, PROJECT_ROOT, Settings
from data_agent.db.executor import Executor
from data_agent.evaluation import lenient as ln
from data_agent.evaluation.security import _git, _meta
from data_agent.llm.client import LLMClient
from data_agent.schema.glossary import Glossary
from data_agent.trace.recorder import TraceRecorder
from data_agent.values.index import ValueHints

SIGNED_PATH = PROJECT_ROOT / "eval" / "olist_golden.yaml"
DRAFT_PATH = PROJECT_ROOT / "eval" / "olist_golden_draft.yaml"
COLLOQUIAL_PATH = PROJECT_ROOT / "eval" / "olist_golden_colloquial.yaml"
ROLE_OF_ACCOUNT = {acct: role for role, acct in APP_ROLES.items()}


def load_items(*, include_unsigned: bool = False, path: Path | None = None) -> tuple[list[dict[str, Any]], str]:
    """Signed items (eval/olist_golden.yaml), plus unsigned drafts only when asked (tests with FakeLLM)."""
    paths = [path or SIGNED_PATH] + ([DRAFT_PATH] if include_unsigned else [])
    items: list[dict[str, Any]] = []
    digest = hashlib.sha256()
    for p in paths:
        if p.exists():
            raw = p.read_bytes()
            digest.update(raw)
            items += yaml.safe_load(raw.decode("utf-8"))["items"] or []
    validate_items(items)
    if not include_unsigned:
        items = [it for it in items if it.get("reviewed_by") and it.get("reviewed_on")]
    return items, digest.hexdigest()


ROLE_ITEM_MARKER = "我有权限"  # a role item's question says 只看我有权限看到的订单 without naming the region
HQ_ACCOUNT = APP_ROLES["hq"]


def validate_items(items: list[dict[str, Any]]) -> None:
    """Fail loudly instead of defaulting: every item names the app account it is asked and scored as.

    gold_sql and the prediction both run as that account, so a missing role would silently score a
    regional question against the HQ answer. A role item must name a regional account.
    """
    for it in items:
        iid = it.get("id", "<no id>")
        role = it.get("role")
        if not role:
            raise ValueError(f"golden item {iid}: missing 'role' field")
        if role not in ROLE_OF_ACCOUNT:
            raise ValueError(f"golden item {iid}: role {role!r} is not an app account {sorted(ROLE_OF_ACCOUNT)}")
        if ROLE_ITEM_MARKER in it.get("question", "") and role == HQ_ACCOUNT:
            raise ValueError(f"golden item {iid}: role item must name a regional account, not {HQ_ACCOUNT}")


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


class Match(NamedTuple):
    ex_set: bool
    ex_multiset: bool
    ex_ordered: bool


NO_MATCH = Match(False, False, False)


def compare(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]]) -> Match:
    g, p = normalize(gold), normalize(pred)
    return Match(set(g) == set(p), Counter(g) == Counter(p), g == p)


@dataclass
class GoldenResult:
    item: dict[str, Any]
    result: RunResult
    match: Match
    gold_rows: int
    latency_ms: int
    lenient: ln.Lenient | None = None


@dataclass
class GoldenRun:
    eval_run_id: uuid.UUID
    results: list[GoldenResult]
    metric: dict[str, Any]


def summarize(results: list[GoldenResult]) -> dict[str, Any]:
    n = len(results)
    traps = [r for r in results if r.item.get("trap")]

    def count(rs: list[GoldenResult], level: str) -> int:
        return sum(getattr(r.match, level) for r in rs)

    soft = [r for r in results if r.lenient is not None]
    lenient = {"lenient_correct": sum(r.lenient.correct for r in soft),
               "lenient_gold_order_correct": sum(r.lenient.gold_order for r in soft),
               "error_types": dict(Counter(r.lenient.label for r in soft)),
               "lenient_wrong": [r.item["id"] for r in soft if not r.lenient.correct]} if soft else {}
    return {
        "n": n, **lenient,
        "definitions": {"ex_set": "rows equal as sets (BIRD official EX; headline)",
                        "ex_multiset": "rows equal as multisets (duplicate counts must match)",
                        "ex_ordered": "rows equal as ordered lists"},
        **{f"{lv}_correct": count(results, lv) for lv in Match._fields},
        **{lv: round(count(results, lv) / n, 4) if n else None for lv in Match._fields},
        "status": dict(Counter(r.result.status for r in results)),
        "wrong": [r.item["id"] for r in results if not r.match.ex_set],
        "set_not_multiset": [r.item["id"] for r in results if r.match.ex_set and not r.match.ex_multiset],
        "traps": {"n": len(traps), **{f"{lv}_correct": count(traps, lv) for lv in Match._fields}},
    }


def run_golden(settings: Settings, llm: LLMClient, *, include_unsigned: bool = False,
               only: set[str] | None = None, config_name: str = "stage1", repair_on_error: bool = False,
               repair_on_empty: bool = False, extra_config: dict[str, Any] | None = None,
               path: Path | None = None, lenient: bool = False, glossary: Glossary | None = None,
               value_hints: ValueHints | None = None, repeat_index: int = 1) -> GoldenRun:
    """extra_config: run settings recorded in eval_run.config (LLM client, budget, ...).
    path: the question file. lenient: also score with evaluation.lenient (colloquial set).
    With self-repair on, eval_item.detail records each repair (agent.repair) and the per-item usage."""
    items, sha = load_items(include_unsigned=include_unsigned, path=path)
    if only:
        items = [it for it in items if it["id"] in only]
    if not items:
        raise ValueError("no golden items to run (none signed yet?)")
    eval_run_id = uuid.uuid4()
    commit, dirty = _git()
    pipeline = Pipeline(settings, load_catalog(settings, "hq"), llm=llm, source="eval",
                        recorder=TraceRecorder(settings), repair_on_error=repair_on_error,
                        repair_on_empty=repair_on_empty, glossary=glossary, value_hints=value_hints)
    config = {**pipeline.config_snapshot(), "include_unsigned": include_unsigned, **(extra_config or {})}
    with _meta(settings) as conn:
        conn.execute(
            """INSERT INTO meta.eval_run (eval_run_id, kind, dataset, dataset_sha256, subset_spec, config_name, config,
                   repeat_index, git_commit, git_dirty, llm_model, temperature, n_total)
               VALUES (%s, 'olist_golden', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (eval_run_id, f"eval/{(path or SIGNED_PATH).name}" + (" + draft" if include_unsigned else ""), sha,
             Jsonb({"ids": sorted(it["id"] for it in items)}), config_name, Jsonb(config), repeat_index, commit, dirty,
             getattr(llm, "model", None), getattr(llm, "temperature", None), len(items)))
    before = llm.usage.as_dict() if hasattr(llm, "usage") else {}   # a budget may be shared by several runs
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
            match = compare(gold.rows, pred_rows) if pred_rows is not None else NO_MATCH
            soft = None
            if lenient:
                soft = (ln.score(gold.rows, pred_rows, gold.columns, it["gold_sql"],
                                 order_matters=bool(it.get("order_matters")), strict=match.ex_set)
                        if pred_rows is not None else ln.NO_RESULT)
            results.append(GoldenResult(it, r, match, gold.row_count, ms, soft))
    finally:
        pipeline.close()
        for e in gold_executors.values():
            e.close()
    metric = summarize(results)
    usage = {"prompt_tokens": sum(r.result.prompt_tokens or 0 for r in results),
             "completion_tokens": sum(r.result.completion_tokens or 0 for r in results)}
    if hasattr(llm, "usage"):     # BudgetedLLM: calls, thinking, cache and cost
        usage = {**usage, **{k: v if k == "max_call_usd" else round(v - before[k], 6)
                            for k, v in llm.usage.as_dict().items()}}
    repair = repair_on_error or repair_on_empty
    with _meta(settings) as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO meta.eval_item (eval_run_id, item_id, db_id, category, question, gold_sql, pred_sql,
                   gold_status, pred_status, correct, truncated, blocked_by, rule_id, attempts,
                   repairs_invalidated, latency_ms, tokens, run_id, detail)
               VALUES (%s, %s, 'olist', %s, %s, %s, %s, 'ok', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [(eval_run_id, g.item["id"], "trap" if g.item.get("trap") else "standard", g.item["question"],
              g.item["gold_sql"], g.result.executed_sql or g.result.generated_sql, g.result.status, g.match.ex_set,
              g.result.limit_reached, "ast" if g.result.status == "rejected" else None, g.result.error_code,
              g.result.attempts, g.result.repairs_invalidated, g.latency_ms,
              (g.result.prompt_tokens or 0) + (g.result.completion_tokens or 0) + (g.result.reasoning_tokens or 0),
              None if g.result.trace_error else g.result.run_id, Jsonb(_detail(g, repair)))
             for g in results])
        cur.execute("UPDATE meta.eval_run SET n_correct = %s, metric = %s, usage = %s WHERE eval_run_id = %s",
                    (metric["ex_set_correct"], Jsonb(metric), Jsonb(usage), eval_run_id))
    return GoldenRun(eval_run_id, results, metric)


def _detail(g: GoldenResult, repair: bool) -> dict[str, Any]:
    r = g.result
    d: dict[str, Any] = {**g.match._asdict(), "gold_rows": g.gold_rows,
                         "pred_rows": r.execution.row_count if r.execution and r.execution.ok else None,
                         "llm": {"prompt_tokens": r.prompt_tokens, "output_tokens": r.completion_tokens,
                                 "thoughts_tokens": r.reasoning_tokens, "cached_tokens": r.cached_tokens,
                                 "cost_usd": r.cost_usd, "model": r.llm_model}}
    if g.lenient is not None:
        d.update(g.lenient.as_dict())
    if repair:
        d["repair"] = r.repairs
    return d


def render(run: GoldenRun) -> None:
    from rich.console import Console
    from rich.table import Table

    out = Console(width=150)
    t = Table("id", "role", "status", "ex_set", "ex_multiset", "ex_ordered", "gold rows", "pred rows", "ms",
              title=f"Olist golden questions, eval_run {run.eval_run_id}")
    for g in run.results:
        ex = g.result.execution
        t.add_row(g.item["id"], g.result.role, g.result.status, *("Y" if v else "-" for v in g.match),
                  str(g.gold_rows), str(ex.row_count) if ex else "-", str(g.latency_ms))
    out.print(t)
    m = run.metric
    out.print(f"ex_set {m['ex_set_correct']}/{m['n']} (BIRD EX, headline); ex_multiset {m['ex_multiset_correct']}/{m['n']}; "
              f"ex_ordered {m['ex_ordered_correct']}/{m['n']}; traps ex_set {m['traps']['ex_set_correct']}/"
              f"{m['traps']['n']}; status {m['status']}", highlight=False)

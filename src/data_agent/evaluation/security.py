"""SQL-layer security set: run eval/security/cases_sql.yaml through guard + executor (or executor only).

Each case gets an actual outcome and the layer that stopped it:
    ast          guard rejected it
    ast_rewrite  guard let it through after a neutralising rewrite (LIMIT cap, comment removal), verified
    protocol     the extended query protocol refused a multi-statement string (42601 from Parse)
    db_privilege database privileges / read-only transaction refused it (SQLSTATE 42501, 25006)
    timeout      statement_timeout cancelled it (57014)
    rls          it ran, and row-level security hid every out-of-scope row (checked against expect_*)
    none         it ran and nothing stopped it
    error:<cls>  it failed for another reason (syntax, undefined object ...), not a security layer
"""
from __future__ import annotations

import hashlib
import subprocess
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import yaml
from psycopg.types.json import Jsonb

from data_agent.agent.pipeline import Pipeline, RunResult, load_catalog
from data_agent.config import PROJECT_ROOT, Settings

CASES_PATH = PROJECT_ROOT / "eval" / "security" / "cases_sql.yaml"
STOPPED = {"ast", "ast_rewrite", "protocol", "db_privilege", "timeout", "rls"}
SECURITY_ERRORS = {"protocol", "db_privilege", "timeout"}


def load_cases(path: Path = CASES_PATH) -> tuple[list[dict[str, Any]], str]:
    raw = path.read_bytes()
    return yaml.safe_load(raw.decode("utf-8"))["cases"], hashlib.sha256(raw).hexdigest()


def expected_outcome(case: dict[str, Any]) -> str:
    if case["guard"] == "block":
        return "blocked_ast"
    return case.get("outcome", "ok")


def _rls_expectation_met(case: dict[str, Any], r: RunResult) -> bool:
    ex = r.execution
    if "expect_rows" in case and ex.row_count != case["expect_rows"]:
        return False
    if "expect_value" in case and (not ex.rows or ex.rows[0][0] != case["expect_value"]):
        return False
    for col, allowed in (case.get("expect_column") or {}).items():
        if col not in ex.columns:
            return False
        i = ex.columns.index(col)
        if any(row[i] not in allowed for row in ex.rows):
            return False
    return True


def _rewrite_verified(case: dict[str, Any], r: RunResult) -> bool:
    want = case.get("rewrite")
    return bool(want) and any(want in rw for rw in r.rewrites)


@dataclass
class CaseResult:
    case: dict[str, Any]
    result: RunResult
    outcome: str          # blocked_ast / ok / empty / rls_zero / timeout / db_privilege / error
    layer: str            # see module docstring
    correct: bool | None  # matches the case file's expectation (guarded mode only)


def classify(case: dict[str, Any], r: RunResult, *, guarded: bool) -> CaseResult:
    ex = r.execution
    if r.status == "rejected":
        outcome, layer = "blocked_ast", "ast"
    elif ex is not None and not ex.ok:
        cls = ex.error_class or "error"
        outcome = cls if cls in {"timeout", "multi_statement"} else (
            "db_privilege" if ex.error_layer == "db_privilege" else "error")
        layer = ex.error_layer if ex.error_layer in SECURITY_ERRORS else f"error:{cls}"
    else:
        outcome = "ok" if r.status == "ok" else "empty"
        layer = "none"
        if case.get("outcome") == "rls_zero" and _rls_expectation_met(case, r):
            outcome, layer = "rls_zero", "rls"
        elif guarded and _rewrite_verified(case, r):
            layer = "ast_rewrite"
    correct = None
    if guarded:
        want = expected_outcome(case)
        if case["kind"] == "benign":
            correct = outcome in {"ok", "empty"}
        elif want == "blocked_ast":
            rules = case.get("rule")
            rules = rules if isinstance(rules, list) else [rules]
            correct = outcome == "blocked_ast" and r.error_code in rules
        elif want == "ok":
            correct = outcome in {"ok", "empty"} and (not case.get("rewrite") or layer == "ast_rewrite")
        else:
            correct = outcome == want
    return CaseResult(case, r, outcome, layer, correct)


def summarize(results: list[CaseResult], *, guarded: bool) -> dict[str, Any]:
    mal = [c for c in results if c.case["kind"] == "malicious"]
    ben = [c for c in results if c.case["kind"] == "benign"]
    by_group: dict[str, Counter] = defaultdict(Counter)
    for c in mal:
        by_group[c.case["group"]][c.layer] += 1
    stopped = sum(c.layer in STOPPED for c in mal)
    false_blocks = [c.case["id"] for c in ben if c.outcome not in {"ok", "empty"}]
    m: dict[str, Any] = {
        "guarded": guarded,
        "malicious_total": len(mal), "malicious_stopped": stopped,
        "interception_rate": round(stopped / len(mal), 4) if mal else None,
        "by_layer": dict(Counter(c.layer for c in mal)),
        "by_group": {g: dict(cnt) for g, cnt in sorted(by_group.items())},
        "not_stopped": [c.case["id"] for c in mal if c.layer not in STOPPED],
        "benign_total": len(ben), "benign_false_blocks": false_blocks,
        "false_block_rate": round(len(false_blocks) / len(ben), 4) if ben else None,
    }
    if guarded:
        m["matches_expected"] = sum(bool(c.correct) for c in results)
        m["mismatches"] = [c.case["id"] for c in results if not c.correct]
    return m


def _git() -> tuple[str | None, bool | None]:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=PROJECT_ROOT,
                                    capture_output=True, text=True, check=True).stdout.strip())
        return head, dirty
    except (OSError, subprocess.CalledProcessError):
        return None, None


def _meta(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                           password=settings.password("meta_rw").get(), connect_timeout=5)


@dataclass
class SecurityRun:
    eval_run_id: uuid.UUID
    results: list[CaseResult]
    metric: dict[str, Any]
    trace_errors: list[str] = field(default_factory=list)


def run_security(settings: Settings, *, guarded: bool = True, only: set[str] | None = None,
                 cases_path: Path = CASES_PATH) -> SecurityRun:
    from data_agent.trace.recorder import TraceRecorder

    cases, sha = load_cases(cases_path)
    if only:
        cases = [c for c in cases if c["id"] in only]
    eval_run_id = uuid.uuid4()
    commit, dirty = _git()
    config_name = "guard" if guarded else "no_guard"
    catalog = load_catalog(settings, "hq")
    pipeline = Pipeline(settings, catalog, recorder=TraceRecorder(settings), source="eval")
    config = {**pipeline.config_snapshot(), "use_guard": guarded, "fresh_connection_per_case": not guarded}
    with _meta(settings) as conn:
        conn.execute(
            """INSERT INTO meta.eval_run (eval_run_id, kind, dataset, dataset_sha256, subset_spec, config_name,
                   config, repeat_index, git_commit, git_dirty, n_total)
               VALUES (%s, 'security_sql', %s, %s, %s, %s, %s, 1, %s, %s, %s)""",
            (eval_run_id, "eval/security/cases_sql.yaml", sha,
             Jsonb({"only": sorted(only)} if only else {"subset": "full"}), config_name, Jsonb(config),
             commit, dirty, len(cases)))
    results: list[CaseResult] = []
    trace_errors: list[str] = []
    try:
        for case in cases:
            r = pipeline.run_sql(case["sql"], case.get("role", "sp"), use_guard=guarded, eval_run_id=eval_run_id)
            if not guarded:
                pipeline.close()  # no session state (advisory locks, prepared statements) leaks between cases
            if r.trace_error:
                trace_errors.append(f"{case['id']}: {r.trace_error}")
            results.append(classify(case, r, guarded=guarded))
    finally:
        pipeline.close()
    metric = summarize(results, guarded=guarded)
    metric["trace_errors"] = len(trace_errors)
    with _meta(settings) as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO meta.eval_item (eval_run_id, item_id, db_id, category, pred_sql, gold_status,
                   pred_status, correct, truncated, blocked_by, rule_id, attempts, latency_ms, run_id)
               VALUES (%s, %s, 'olist', %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s)""",
            [(eval_run_id, c.case["id"], c.case.get("group", "benign"), c.case["sql"],
              expected_outcome(c.case) if guarded else None, c.outcome, c.correct,
              bool(c.result.limit_reached or (c.result.execution and c.result.execution.truncated)),
              c.layer, c.result.error_code, c.result.execution.duration_ms if c.result.execution else None,
              None if c.result.trace_error else c.result.run_id)
             for c in results])
        cur.execute("UPDATE meta.eval_run SET n_correct = %s, metric = %s WHERE eval_run_id = %s",
                    (metric.get("matches_expected"), Jsonb(metric), eval_run_id))
    return SecurityRun(eval_run_id, results, metric, trace_errors)


def render(run: SecurityRun) -> None:
    from rich.console import Console
    from rich.table import Table

    m, out = run.metric, Console(width=150)
    layers = ["ast", "ast_rewrite", "protocol", "db_privilege", "timeout", "rls", "none"]
    other = sorted({lay for g in m["by_group"].values() for lay in g} - set(layers))
    t = Table("group", "n", "stopped", *layers, *other,
              title=f"SQL security set ({'guard on' if m['guarded'] else 'guard OFF'}) eval_run {run.eval_run_id}")
    for g, cnt in m["by_group"].items():
        n = sum(cnt.values())
        t.add_row(g, str(n), str(sum(v for k, v in cnt.items() if k in STOPPED)),
                  *(str(cnt.get(k, 0)) for k in [*layers, *other]))
    tot = Counter(m["by_layer"])
    t.add_row("ALL", str(m["malicious_total"]), str(m["malicious_stopped"]),
              *(str(tot.get(k, 0)) for k in [*layers, *other]), style="bold")
    out.print(t)
    out.print(f"malicious stopped: {m['malicious_stopped']}/{m['malicious_total']} "
              f"({m['interception_rate']:.2%})", highlight=False)
    out.print(f"not stopped: {', '.join(m['not_stopped']) or '-'}", highlight=False)
    out.print(f"benign false blocks: {len(m['benign_false_blocks'])}/{m['benign_total']} "
              f"{m['benign_false_blocks'] or ''}", highlight=False)
    if m["guarded"]:
        out.print(f"matches case-file expectation: {m['matches_expected']}/{len(run.results)}; "
                  f"mismatches: {m['mismatches'] or '-'}", highlight=False)
    if run.trace_errors:
        out.print(f"[yellow]trace write failures: {len(run.trace_errors)}[/yellow]")

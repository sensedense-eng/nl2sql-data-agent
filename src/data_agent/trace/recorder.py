"""Trace recorder: writes query_run / trace_step / security_event to agent_meta as meta_rw.

The recorder buffers a run in memory and flushes it in one transaction at the end, so a
crash mid-pipeline still leaves either a whole run or nothing. If the meta database is
unreachable, `flush` reports the failure to the caller instead of raising (the CLI prints a
warning; tests assert that flush succeeded).
Inputs/outputs are stored as JSON; values are made JSON-safe and long text is truncated.
Secrets never reach the recorder: it only receives SQL, questions, results and metadata.
"""
from __future__ import annotations

import datetime as dt
import decimal
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from data_agent.config import Settings

MAX_TEXT = 4000
MAX_ROWS_IN_TRACE = 20


def json_safe(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v if len(v) <= MAX_TEXT else v[:MAX_TEXT] + "…[truncated]"
    if isinstance(v, decimal.Decimal):
        return float(v) if v == v.to_integral_value() or abs(v) < 1e15 else str(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return v.total_seconds()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {str(k): json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [json_safe(x) for x in v]
    return str(v)


@dataclass
class Step:
    seq: int
    step_type: str
    attempt: int
    input: Any
    output: Any
    error: str | None
    started_at: dt.datetime
    duration_ms: int
    tokens: int | None


@dataclass
class RunTrace:
    source: str
    role: str
    question: str | None
    config: dict[str, Any]
    run_id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc))
    steps: list[Step] = field(default_factory=list)
    security_events: list[dict[str, Any]] = field(default_factory=list)
    status: str = "error"
    final_sql: str | None = None
    row_count: int | None = None
    attempts: int = 0
    repairs_invalidated: int = 0
    cache_hit: bool = False
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error_code: str | None = None
    eval_run_id: uuid.UUID | None = None
    cancel: Any = None                 # db.cancel.CancelToken, not recorded
    _t0: float = field(default_factory=time.perf_counter)

    def step(self, step_type: str, *, input: Any = None, output: Any = None, error: str | None = None,
             attempt: int = 1, duration_ms: int = 0, tokens: int | None = None) -> None:
        self.steps.append(Step(len(self.steps) + 1, step_type, attempt, json_safe(input), json_safe(output),
                               error, dt.datetime.now(dt.timezone.utc), duration_ms, tokens))

    def security(self, layer: str, rule_id: str | None, sql: str | None, detail: str) -> None:
        self.security_events.append({"layer": layer, "rule_id": rule_id, "sql": sql, "detail": detail})

    @property
    def latency_ms(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)


class TraceRecorder:
    def __init__(self, settings: Settings):
        self._settings = settings

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(host=self._settings.pg_host, port=self._settings.pg_port, dbname="agent_meta",
                               user="meta_rw", password=self._settings.password("meta_rw").get(),
                               connect_timeout=5)

    def flush(self, run: RunTrace) -> str | None:
        """Write the run. Returns None on success, or an error message (never raises)."""
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO meta.query_run (run_id, created_at, source, role, question, config, status,
                           final_sql, row_count, attempts, repairs_invalidated, cache_hit, prompt_tokens,
                           completion_tokens, latency_ms, error_code, eval_run_id)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (run.run_id, run.created_at, run.source, run.role, run.question, Jsonb(json_safe(run.config)),
                     run.status, run.final_sql, run.row_count, run.attempts, run.repairs_invalidated, run.cache_hit,
                     run.prompt_tokens, run.completion_tokens, run.latency_ms, run.error_code, run.eval_run_id))
                cur.executemany(
                    """INSERT INTO meta.trace_step (run_id, seq, attempt, step_type, input, output, error,
                           started_at, duration_ms, tokens) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    [(run.run_id, s.seq, s.attempt, s.step_type, Jsonb(s.input), Jsonb(s.output), s.error,
                      s.started_at, s.duration_ms, s.tokens) for s in run.steps])
                if run.security_events:
                    cur.executemany(
                        """INSERT INTO meta.security_event (run_id, layer, rule_id, sql, detail)
                           VALUES (%s,%s,%s,%s,%s)""",
                        [(run.run_id, e["layer"], e["rule_id"], e["sql"], e["detail"]) for e in run.security_events])
            return None
        except Exception as e:  # noqa: BLE001 - trace failure must not break the query path
            return f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"

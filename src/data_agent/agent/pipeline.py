"""Stage 1 pipeline: generate -> guard -> execute -> trace. No retrieval, few-shot or repair.

BIRD evaluation (stage 2, T7) runs the same code with three injections: an English prompt set
(generator.BIRD) plus the item's evidence, the item's guard policy (bird.policy), and a fixed executor
(Executor.for_bird: bird_ro on database bird). With a fixed executor the role is only a trace label.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from data_agent.config import Settings, resolve_role
from data_agent.db.executor import ExecResult, Executor
from data_agent.llm.client import LLMClient, LLMError
from data_agent.schema.catalog import Catalog, build_catalog
from data_agent.sql import generator
from data_agent.sql.guard import SECURITY, GuardPolicy, GuardResult, check
from data_agent.trace.recorder import MAX_ROWS_IN_TRACE, RunTrace, TraceRecorder
from data_agent.values.index import ValueHints

# status values written to query_run.status
OK, EMPTY, REJECTED, ERROR, TIMEOUT, CANNOT_ANSWER, LLM_ERROR = (
    "ok", "empty", "rejected", "error", "timeout", "cannot_answer", "llm_error")


@dataclass
class RunResult:
    run_id: uuid.UUID
    role: str
    status: str
    question: str | None = None
    generated_sql: str | None = None
    executed_sql: str | None = None
    guard: GuardResult | None = None
    execution: ExecResult | None = None
    error_code: str | None = None
    message: str = ""
    llm_provider: str | None = None
    llm_model: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None     # visible output only; reasoning is counted apart, never twice
    reasoning_tokens: int | None = None      # thinking tokens, when the client reports them (billed as output)
    cached_tokens: int | None = None
    cost_usd: float | None = None            # when the client is budgeted (llm.budget)
    trace_error: str | None = None
    rewrites: list[str] = field(default_factory=list)
    # True when the guard imposed or lowered the LIMIT and the result filled it: rows may be missing
    limit_reached: bool = False


def load_catalog(settings: Settings, role: str) -> Catalog:
    """Catalog read with the role's own account (metadata only)."""
    account = resolve_role(role)
    with psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="olist", user=account,
                         password=settings.password(account).get(), connect_timeout=10) as conn:
        return build_catalog(conn)


class Pipeline:
    def __init__(self, settings: Settings, catalog: Catalog, *, llm: LLMClient | None = None,
                 recorder: TraceRecorder | None = None, source: str = "cli",
                 policy: GuardPolicy | None = None, executor: Executor | None = None,
                 prompts: generator.PromptSet = generator.OLIST, value_hints: ValueHints | None = None,
                 fewshot: Any | None = None):
        self.settings = settings
        self.catalog = catalog
        self.llm = llm
        self.recorder = recorder
        self.source = source
        self.policy = policy or GuardPolicy(
            allowed_schema=catalog.schema, allowed_tables=frozenset(catalog.table_names),
            default_limit=settings.default_limit, max_limit=settings.max_limit)
        self._executors: dict[str, Executor] = {}
        self._fixed_executor = executor      # not closed by close(): the caller owns it
        self.prompts = prompts
        self.value_hints = value_hints   # configuration A+V; None = configuration A
        self.fewshot = fewshot           # configuration +F (bird.fewshot.FewShot); None = no examples
        self._schema_text = catalog.render()

    def close(self) -> None:
        for ex in self._executors.values():
            ex.close()
        self._executors.clear()

    def __enter__(self) -> "Pipeline":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _check_role(self, role: str) -> None:
        if self._fixed_executor is None:
            resolve_role(role)   # refuses anything outside the app role mapping

    def _executor(self, role: str) -> Executor:
        if self._fixed_executor is not None:
            return self._fixed_executor
        if role not in self._executors:
            self._executors[role] = Executor.for_role(self.settings, role)
        return self._executors[role]

    def config_snapshot(self) -> dict[str, Any]:
        llm_model = getattr(self.llm, "model", None)
        return {"stage": 1, "prompt_version": self.prompts.version,
                "llm_provider": getattr(self.llm, "provider", None), "llm_model": llm_model,
                "thinking": getattr(self.llm, "thinking", None),
                "temperature": getattr(self.llm, "temperature", None), "retrieval": False,
                "fewshot": self.fewshot.config() if self.fewshot else False,
                "value_hints": self.value_hints.config() if self.value_hints else False,
                "repair_on_error": False, "repair_on_empty": False,
                "default_limit": self.policy.default_limit, "max_limit": self.policy.max_limit,
                "statement_timeout_ms": (self._fixed_executor.timeout_ms if self._fixed_executor
                                         else self.settings.statement_timeout_ms),
                **({"database": self._fixed_executor.dbname, "account": self._fixed_executor.account}
                   if self._fixed_executor else {})}

    # ------------------------------------------------------------------ public API
    def ask(self, question: str, role: str, *, eval_run_id: uuid.UUID | None = None,
            evidence: str = "") -> RunResult:
        self._check_role(role)
        if self.llm is None:
            raise RuntimeError("Pipeline.ask needs an LLM client")
        run = RunTrace(source=self.source, role=role, question=question, config=self.config_snapshot(),
                       eval_run_id=eval_run_id)
        res = RunResult(run_id=run.run_id, role=role, status=ERROR, question=question)
        hints = ""
        blocks: list[str] = []
        if self.fewshot is not None:
            t = time.perf_counter()
            fs = self.fewshot.examples(question, evidence)
            if fs.block:
                blocks.append(fs.block)
            run.step("fewshot", input={"question": question, "evidence": evidence or None}, output=fs.trace(),
                     duration_ms=_ms(t))
        if self.value_hints is not None:
            t = time.perf_counter()
            h = self.value_hints.hint(question, evidence)
            hints = h.block
            # every matched column with its values, shown or not: for "hinted but unused" and
            # "should have been hinted" analysis
            run.step("value_hints", input={"candidates": h.candidates}, output=h.trace(), duration_ms=_ms(t))
        if hints:
            blocks.append(hints)
        hints = "\n\n".join(blocks)
        t0 = time.perf_counter()
        try:
            gen = generator.generate(self.llm, question, self._schema_text, evidence=evidence, hints=hints,
                                     prompts=self.prompts)
        except LLMError as e:
            run.step("generate", input={"question": question, "evidence": evidence or None}, error=str(e),
                     duration_ms=_ms(t0))
            return self._finish(run, res, LLM_ERROR, "llm_error", str(e))
        resp, ext = gen.response, gen.extraction
        res.llm_provider = resp.provider
        visible = resp.completion_tokens
        if resp.output_includes_reasoning and visible is not None:   # DeepSeek: completion contains reasoning
            visible -= resp.reasoning_tokens or 0
        res.llm_model, res.prompt_tokens, res.completion_tokens = resp.response_model, resp.prompt_tokens, visible
        res.reasoning_tokens, res.cached_tokens, res.cost_usd = resp.reasoning_tokens, resp.cached_tokens, resp.cost_usd
        run.prompt_tokens, run.completion_tokens = resp.prompt_tokens, visible
        run.step("generate", input={"question": question, "evidence": evidence or None,
                                    "prompt_version": self.prompts.version},
                 output={"raw": resp.text, "sql": ext.sql, "error_code": ext.error_code, "detail": ext.detail,
                         "provider": resp.provider, "request_model": resp.request_model, "response_model": resp.response_model,
                         "thinking": resp.thinking, "reasoning_chars": resp.reasoning_chars, "reasoning_tokens": resp.reasoning_tokens,
                         "finish_reason": resp.finish_reason, "cached_tokens": resp.cached_tokens,
                         "cost_usd": resp.cost_usd},
                 duration_ms=resp.latency_ms,
                 tokens=(resp.prompt_tokens or 0) + (visible or 0) + (resp.reasoning_tokens or 0))
        run.attempts = 1
        if ext.sql is None:
            status = CANNOT_ANSWER if ext.error_code == "cannot_answer" else ERROR
            return self._finish(run, res, status, ext.error_code, ext.detail)
        res.generated_sql = ext.sql
        return self._guard_and_execute(run, res, ext.sql, use_guard=True)

    def run_sql(self, sql: str, role: str, *, use_guard: bool = True, eval_run_id: uuid.UUID | None = None) -> RunResult:
        """Guard + execute a given SQL (no LLM). use_guard=False only for the layer-2/3 measurement."""
        self._check_role(role)
        run = RunTrace(source=self.source, role=role, question=None,
                       config={**self.config_snapshot(), "llm_provider": None, "llm_model": None, "thinking": None, "temperature": None,
                               "use_guard": use_guard},
                       eval_run_id=eval_run_id)
        res = RunResult(run_id=run.run_id, role=role, status=ERROR, generated_sql=sql)
        run.attempts = 1
        return self._guard_and_execute(run, res, sql, use_guard=use_guard)

    # ------------------------------------------------------------------ internals
    def _guard_and_execute(self, run: RunTrace, res: RunResult, sql: str, *, use_guard: bool) -> RunResult:
        if use_guard:
            t = time.perf_counter()
            g = check(sql, self.policy)
            res.guard, res.rewrites = g, g.rewrites
            run.step("guard", input={"sql": sql},
                     output={"ok": g.ok, "rule_id": g.rule_id, "category": g.category, "message": g.message,
                             "sql": g.sql, "rewrites": g.rewrites}, duration_ms=_ms(t))
            if not g.ok:
                if g.category == SECURITY:
                    run.security("ast", g.rule_id, sql, g.message)
                return self._finish(run, res, REJECTED, g.rule_id, g.message)
            to_run = g.sql
        else:
            to_run = sql
        res.executed_sql = to_run
        run.final_sql = to_run
        ex = self._executor(res.role).run(to_run)
        res.execution = ex
        run.step("execute", input={"sql": to_run},
                 output={"ok": ex.ok, "columns": ex.columns, "row_count": ex.row_count, "truncated": ex.truncated,
                         "rows_sample": ex.rows[:MAX_ROWS_IN_TRACE], "error_class": ex.error_class,
                         "sqlstate": ex.sqlstate},
                 error=ex.error_message or None, duration_ms=ex.duration_ms)
        if not ex.ok:
            if ex.error_layer:
                run.security(ex.error_layer, ex.sqlstate, to_run, ex.error_message)
            status = TIMEOUT if ex.error_class in {"timeout", "lock_timeout"} else ERROR
            return self._finish(run, res, status, ex.error_class, ex.error_message)
        run.row_count = ex.row_count
        imposed = self._imposed_limit(res.rewrites)
        res.limit_reached = imposed is not None and ex.row_count >= imposed
        return self._finish(run, res, OK if ex.row_count else EMPTY, None, "")

    def _imposed_limit(self, rewrites: list[str]) -> int | None:
        for rw in rewrites:
            if rw.startswith("G10: added LIMIT"):
                return self.policy.default_limit
            if rw.startswith("G10: LIMIT") and "capped" in rw:
                return self.policy.max_limit
        return None

    def _finish(self, run: RunTrace, res: RunResult, status: str, code: str | None, message: str) -> RunResult:
        run.status, run.error_code = status, code
        res.status, res.error_code, res.message = status, code, message
        if self.recorder is not None:
            res.trace_error = self.recorder.flush(run)
        return res


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)

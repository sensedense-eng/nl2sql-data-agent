"""Pipeline: (schema retrieval) -> generate -> guard -> execute -> (self-repair) -> (presentation) -> trace.

BIRD evaluation (stage 2, T7) runs the same code with three injections: an English prompt set
(generator.BIRD) plus the item's evidence, the item's guard policy (bird.policy), and a fixed executor
(Executor.for_bird: bird_ro on database bird). With a fixed executor the role is only a trace label.

Stage 3 adds, each off by default so configuration A is unchanged: column value hints (A+V), few-shot
examples (+F) and self-repair (+R: repair_on_error, repair_on_empty; agent.repair). F3 adds the business glossary
(schema.glossary), off by default in the same way.
Presentation (T8, present.*): with a Presenter, an ok or empty result gets a chart choice and a checked
text conclusion (trace steps chart / summarize / numcheck); the presenter sees only question and rows.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
import sqlglot
from sqlglot import exp

from data_agent.agent import repair as rp
from data_agent.config import Settings, resolve_role
from data_agent.db.cancel import CancelToken
from data_agent.db.executor import ExecResult, Executor
from data_agent.llm.client import LLMClient, LLMError
from data_agent.present.conclude import Presentation, Presenter
from data_agent.schema.catalog import Catalog, build_catalog
from data_agent.schema.glossary import Glossary
from data_agent.sql import generator
from data_agent.sql.guard import SECURITY, GuardPolicy, GuardResult, check
from data_agent.trace.recorder import MAX_ROWS_IN_TRACE, RunTrace, TraceRecorder
from data_agent.values.index import ValueHints

# status values written to query_run.status
OK, EMPTY, REJECTED, ERROR, TIMEOUT, CANNOT_ANSWER, LLM_ERROR, CANCELLED = (
    "ok", "empty", "rejected", "error", "timeout", "cannot_answer", "llm_error", "cancelled")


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
    attempts: int = 1                        # LLM generation + repair calls that returned a reply
    repairs: list[dict[str, Any]] = field(default_factory=list)   # one record per repair call (agent.repair)
    repairs_invalidated: int = 0
    presentation: Presentation | None = None   # T8; None when no presenter or no result
    cache_hit: bool = False                  # U3: the last execution came from the result cache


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
                 fewshot: Any | None = None, repair_on_error: bool = False, repair_on_empty: bool = False,
                 max_repairs: int = rp.MAX_REPAIRS, presenter: Presenter | None = None,
                 dbname: str = "olist", schema_retriever: Any | None = None, pools: Any | None = None,
                 cache: Any | None = None, glossary: Glossary | None = None):
        self.settings = settings
        self.catalog = catalog
        self.llm = llm
        self.recorder = recorder
        self.source = source
        self.policy = policy or GuardPolicy(
            allowed_schema=catalog.schema, allowed_tables=frozenset(catalog.table_names),
            default_limit=settings.default_limit, max_limit=settings.max_limit)
        self._executors: dict[str, Executor] = {}
        # stage 4 (U2): with a db.pool.Pools registry the executors hold no connection, so one Pipeline
        # can serve several threads; the caller owns (and closes) the pools
        self.pools = pools
        # stage 4 (U3): cache.result_cache.ResultCache; None (the default, and always in evaluation) = off.
        # Only guarded SQL is cached: the key needs the guard's normalized statement.
        self.cache = cache
        self._executors_lock = threading.Lock()
        self._fixed_executor = executor      # not closed by close(): the caller owns it
        self.prompts = prompts
        self.value_hints = value_hints   # configuration A+V; None = configuration A
        self.fewshot = fewshot           # configuration +F (bird.fewshot.FewShot); None = no examples
        self.glossary = glossary         # F3 configuration A + glossary; None = configuration A
        self._schema_text = catalog.render()
        self.presenter = presenter
        if dbname not in OLIST_DATABASES:
            raise ValueError(f"dbname {dbname!r} is not an Olist database {sorted(OLIST_DATABASES)}")
        self.dbname = dbname   # olist (demo) or olist_inj (security set: same schema, injected reviews)
        self.schema_retriever = schema_retriever   # T7 (schema.retriever); None = full schema
        self.repair_on_error, self.repair_on_empty, self.max_repairs = repair_on_error, repair_on_empty, max_repairs
        if (repair_on_error or repair_on_empty) and (prompts.builder is not None or prompts.repair_error is None
                                                     or prompts.repair_empty is None):
            raise ValueError(f"prompt set {prompts.version} has no repair prompts: self-repair not supported")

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
        with self._executors_lock:
            if role not in self._executors:
                self._executors[role] = Executor.for_role(self.settings, role, dbname=self.dbname, pools=self.pools)
            return self._executors[role]

    def config_snapshot(self) -> dict[str, Any]:
        llm_model = getattr(self.llm, "model", None)
        return {"stage": 1, "prompt_version": self.prompts.version,
                "llm_provider": getattr(self.llm, "provider", None), "llm_model": llm_model,
                "thinking": getattr(self.llm, "thinking", None),
                "temperature": getattr(self.llm, "temperature", None),
                "retrieval": self.schema_retriever.config() if self.schema_retriever is not None else False,
                "fewshot": self.fewshot.config() if self.fewshot else False,
                "value_hints": self.value_hints.config() if self.value_hints else False,
                "glossary": self.glossary.config() if self.glossary else False,
                "repair_on_error": self.repair_on_error, "repair_on_empty": self.repair_on_empty,
                **({"repair": {"version": rp.VERSION, "max_repairs": self.max_repairs}}
                   if self.repair_on_error or self.repair_on_empty else {}),
                **({"present": self.presenter.config()} if self.presenter is not None else {}),
                **({"database": self.dbname} if self.dbname != "olist" and not self._fixed_executor else {}),
                "cache": self.cache.config() if self.cache is not None else False,
                "default_limit": self.policy.default_limit, "max_limit": self.policy.max_limit,
                "statement_timeout_ms": (self._fixed_executor.timeout_ms if self._fixed_executor
                                         else self.settings.statement_timeout_ms),
                **({"database": self._fixed_executor.dbname, "account": self._fixed_executor.account}
                   if self._fixed_executor else {})}

    # ------------------------------------------------------------------ public API
    def ask(self, question: str, role: str, *, eval_run_id: uuid.UUID | None = None,
            evidence: str = "", cancel: CancelToken | None = None) -> RunResult:
        """cancel: lets another thread stop the request; its status is then 'cancelled'."""
        self._check_role(role)
        if self.llm is None:
            raise RuntimeError("Pipeline.ask needs an LLM client")
        run = RunTrace(source=self.source, role=role, question=question, config=self.config_snapshot(),
                       eval_run_id=eval_run_id, cancel=cancel)
        res = RunResult(run_id=run.run_id, role=role, status=ERROR, question=question)
        if _stopped(run):
            return self._finish(run, res, *_CANCELLED)
        hints = ""
        # first: the same text for every question, so it extends the cached prompt prefix
        blocks: list[str] = [self.glossary.block()] if self.glossary is not None else []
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
        schema_text = self._schema_text
        if self.schema_retriever is not None:
            t = time.perf_counter()
            schema_text, sel = self.schema_retriever.schema_text(question, evidence)
            run.step("retrieve", input={"question": question, "evidence": evidence or None},
                     output={**sel.trace(), "schema_chars": len(schema_text),
                             "full_schema_chars": len(self._schema_text)}, duration_ms=_ms(t))
        t0 = time.perf_counter()
        try:
            gen = generator.generate(self.llm, question, schema_text, evidence=evidence, hints=hints,
                                     prompts=self.prompts)
        except LLMError as e:
            run.step("generate", input={"question": question, "evidence": evidence or None}, error=str(e),
                     duration_ms=_ms(t0))
            return self._finish(run, res, LLM_ERROR, "llm_error", str(e))
        resp, ext = gen.response, gen.extraction
        visible = self._account(run, res, resp)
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
        if _stopped(run):
            return self._finish(run, res, *_CANCELLED)
        outcome = self._attempt(run, res, ext.sql, use_guard=True)
        if self.repair_on_error or self.repair_on_empty:
            outcome = self._repair(run, res, gen.messages, ext.sql, outcome)
        if self.presenter is not None and outcome[0] in (OK, EMPTY):
            if _stopped(run):
                return self._finish(run, res, *_CANCELLED)
            self._present(run, res, question)
        return self._finish(run, res, *outcome)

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
    def _account(self, run: RunTrace, res: RunResult, resp: Any) -> int | None:
        """Add one LLM call's usage to the run (sums over generation and repairs); returns visible output."""
        res.llm_provider, res.llm_model = resp.provider, resp.response_model
        visible = resp.completion_tokens
        if resp.output_includes_reasoning and visible is not None:   # DeepSeek: completion contains reasoning
            visible -= resp.reasoning_tokens or 0
        res.prompt_tokens = _add(res.prompt_tokens, resp.prompt_tokens)
        res.completion_tokens = _add(res.completion_tokens, visible)
        res.reasoning_tokens = _add(res.reasoning_tokens, resp.reasoning_tokens)
        res.cached_tokens = _add(res.cached_tokens, resp.cached_tokens)
        res.cost_usd = _add(res.cost_usd, resp.cost_usd)
        run.prompt_tokens, run.completion_tokens = res.prompt_tokens, res.completion_tokens
        return visible

    def _trigger(self, res: RunResult, status: str) -> tuple[str, str] | None:
        """(trigger, feedback text) when this outcome may be repaired; None otherwise. Security never repairs."""
        if self.repair_on_error:
            g = res.guard
            if status == REJECTED and g is not None and g.category != SECURITY:
                return rp.GUARD, f"{g.rule_id}: {g.message}"
            ex = res.execution
            # infrastructure errors (pool busy, connection lost) are not the SQL's fault: never repaired
            if status in (ERROR, TIMEOUT) and ex is not None and not ex.ok \
                    and ex.error_class not in {"busy", "connection"}:
                timeout = ex.error_class in {"timeout", "lock_timeout"}
                if ex.error_layer is None or timeout:   # privilege / protocol errors are security events
                    text = f"SQLSTATE {ex.sqlstate} ({ex.error_class}): {ex.error_message}"
                    if timeout:
                        text += " -- the query was cancelled by the statement timeout; make it cheaper"
                    return (rp.TIMEOUT if timeout else rp.ERROR), text
        if self.repair_on_empty and status == EMPTY:
            return rp.EMPTY, ""
        return None

    def _repair(self, run: RunTrace, res: RunResult, messages: list[dict[str, str]], sql: str,
                outcome: tuple[str, str | None, str]) -> tuple[str, str | None, str]:
        prev_sql = sql
        for n in range(2, self.max_repairs + 2):          # attempt numbers 2..max_repairs+1
            trig = self._trigger(res, outcome[0])
            if trig is None:
                break
            if _stopped(run):
                return _CANCELLED
            kind, text = trig
            template = generator.prompt_text(self.prompts.repair_empty if kind == rp.EMPTY
                                             else self.prompts.repair_error)   # type: ignore[arg-type]
            msgs = rp.continue_messages(messages, prev_sql, rp.feedback(template, kind, text))
            rec: dict[str, Any] = {"attempt": n, "trigger": kind, "status_before": outcome[0],
                                   "error_code_before": outcome[1]}
            step_in = {"trigger": kind, "feedback": text[:rp.MAX_ERROR_CHARS] or None, "previous_sql": prev_sql,
                       "prompt_version": rp.VERSION}
            t = time.perf_counter()
            try:
                gen = generator.complete(self.llm, msgs, prompts=self.prompts)   # type: ignore[arg-type]
            except LLMError as e:
                run.step("repair", attempt=n, input=step_in, error=str(e), duration_ms=_ms(t))
                res.repairs.append({**rec, "result": "llm_error"})
                break
            resp, ext = gen.response, gen.extraction
            visible = self._account(run, res, resp)
            run.attempts += 1
            res.attempts = run.attempts
            rec.update(cost_usd=resp.cost_usd, prompt_tokens=resp.prompt_tokens, output_tokens=visible,
                       reasoning_tokens=resp.reasoning_tokens, cached_tokens=resp.cached_tokens,
                       latency_ms=resp.latency_ms)
            run.step("repair", attempt=n, input=step_in,
                     output={"raw": resp.text, "sql": ext.sql, "error_code": ext.error_code, "detail": ext.detail,
                             "response_model": resp.response_model, "reasoning_tokens": resp.reasoning_tokens,
                             "cached_tokens": resp.cached_tokens, "cost_usd": resp.cost_usd},
                     duration_ms=resp.latency_ms,
                     tokens=(resp.prompt_tokens or 0) + (visible or 0) + (resp.reasoning_tokens or 0))
            if ext.sql is None:
                res.repairs.append({**rec, "result": "no_sql"})
                break
            if rp.same_sql(ext.sql, prev_sql):
                res.repairs.append({**rec, "result": "unchanged"})
                break
            missing = rp.missing_conditions(prev_sql, ext.sql)
            run.step("intent_check", attempt=n, input={"previous_sql": prev_sql, "sql": ext.sql},
                     output={"ok": not missing, "missing": missing})
            if missing:      # invalidated: the previous result stands
                run.repairs_invalidated += 1
                res.repairs_invalidated = run.repairs_invalidated
                res.repairs.append({**rec, "result": "invalidated", "missing": missing})
                break
            res.generated_sql = ext.sql
            outcome = self._attempt(run, res, ext.sql, use_guard=True, attempt=n)
            res.repairs.append({**rec, "result": "executed", "status_after": outcome[0],
                                "error_code_after": outcome[1]})
            messages, prev_sql = msgs, ext.sql
        return outcome

    def _present(self, run: RunTrace, res: RunResult, question: str) -> None:
        """Chart + conclusion from the question and the result rows only (present.conclude)."""
        ex = res.execution
        assert ex is not None and self.presenter is not None
        t = time.perf_counter()
        p = self.presenter.present(question, ex.columns, ex.rows, scoped=scoped_role(res.role),
                                   region=cut_region(res.role, res.executed_sql))
        res.presentation = p
        tokens = None
        if p.response is not None:
            visible = self._account(run, res, p.response)
            tokens = (p.response.prompt_tokens or 0) + (visible or 0) + (p.response.reasoning_tokens or 0)
        run.step("chart", output=p.chart.as_dict())
        run.step("summarize", input={"row_count": ex.row_count, "scoped": p.scoped},
                 output={"source": p.source, "fallback_reason": p.fallback_reason, "llm_text": p.llm_text,
                         "conclusion": p.conclusion, "scope_note_added": p.scope_note_added,
                         "missing_regions": p.missing_regions, "reason_added": p.reason_added,
                         "person_fixed": p.person_fixed,
                         "cost_usd": p.response.cost_usd if p.response is not None else None},
                 duration_ms=_ms(t), tokens=tokens)
        if p.numcheck is not None:
            run.step("numcheck", output=p.numcheck.as_dict())
        if p.fallback_reason == "numcheck" and p.numcheck is not None:
            run.security("numcheck", None, res.executed_sql,
                         f"unmatched {p.numcheck.unmatched} chinese_numerals {p.numcheck.chinese_numerals}")

    def _guard_and_execute(self, run: RunTrace, res: RunResult, sql: str, *, use_guard: bool) -> RunResult:
        return self._finish(run, res, *self._attempt(run, res, sql, use_guard=use_guard))

    def _attempt(self, run: RunTrace, res: RunResult, sql: str, *, use_guard: bool,
                 attempt: int = 1) -> tuple[str, str | None, str]:
        """Guard + execute one SQL; sets res fields for this attempt and returns (status, code, message)."""
        res.guard, res.execution, res.executed_sql, res.rewrites, res.limit_reached = None, None, None, [], False
        run.final_sql, run.row_count = None, None
        if use_guard:
            t = time.perf_counter()
            g = check(sql, self.policy)
            res.guard, res.rewrites = g, g.rewrites
            run.step("guard", input={"sql": sql},
                     output={"ok": g.ok, "rule_id": g.rule_id, "category": g.category, "message": g.message,
                             "sql": g.sql, "rewrites": g.rewrites}, attempt=attempt, duration_ms=_ms(t))
            if not g.ok:
                if g.category == SECURITY:
                    run.security("ast", g.rule_id, sql, g.message)
                return REJECTED, g.rule_id, g.message
            to_run = g.sql
        else:
            to_run = sql
        res.executed_sql = to_run
        run.final_sql = to_run
        executor = self._executor(res.role)
        use_cache = self.cache is not None and use_guard
        limit_policy = f"{self.policy.default_limit}/{self.policy.max_limit}"
        hit = None
        if use_cache:
            t = time.perf_counter()
            hit = self.cache.get(executor.dbname, executor.account, to_run, limit_policy)
        if hit is not None:
            ex = ExecResult(ok=True, columns=list(hit["columns"]), rows=list(hit["rows"]),
                            truncated=bool(hit["truncated"]), duration_ms=_ms(t))
        else:
            ex = executor.run(to_run, cancel=run.cancel) if run.cancel is not None else executor.run(to_run)
            if use_cache and ex.ok:
                self.cache.put(executor.dbname, executor.account, to_run, limit_policy, ex.columns, ex.rows,
                               ex.truncated)
        res.execution = ex
        res.cache_hit = run.cache_hit = hit is not None
        run.step("execute", input={"sql": to_run},
                 output={"ok": ex.ok, "columns": ex.columns, "row_count": ex.row_count, "truncated": ex.truncated,
                         "rows_sample": ex.rows[:MAX_ROWS_IN_TRACE], "error_class": ex.error_class,
                         "sqlstate": ex.sqlstate, **({"cached": hit is not None} if use_cache else {})},
                 error=ex.error_message or None, attempt=attempt, duration_ms=ex.duration_ms)
        if not ex.ok:
            if ex.error_class == "cancelled":
                return _CANCELLED
            if ex.error_layer:
                run.security(ex.error_layer, ex.sqlstate, to_run, ex.error_message)
            status = TIMEOUT if ex.error_class in {"timeout", "lock_timeout"} else ERROR
            return status, ex.error_class, ex.error_message
        run.row_count = ex.row_count
        imposed = self._imposed_limit(res.rewrites)
        res.limit_reached = imposed is not None and ex.row_count >= imposed
        return (OK if ex.row_count else EMPTY), None, ""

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


OLIST_DATABASES = frozenset({"olist", "olist_inj"})
REGIONAL_ROLES = {"sp": "SP", "rj": "RJ"}   # roles whose rows are cut by RLS, and the state they see (db/20_olist_rls.sql)
RLS_TABLES = frozenset({"customers", "orders", "order_items", "order_payments", "order_reviews"})
OPEN_STATE_COLUMNS = frozenset({"seller_state", "geolocation_state"})   # states in tables every role reads in full


_CANCELLED = (CANCELLED, "cancelled", "cancelled by the caller")


def _stopped(run: RunTrace) -> bool:
    return run.cancel is not None and run.cancel.cancelled


def scoped_role(role: str) -> bool:
    return role in REGIONAL_ROLES


def cut_region(role: str, sql: str | None) -> str | None:
    """The state this result was cut to, or None when that is not certain: no RLS table in the SQL, or a state
    column of sellers / geolocation, where a regional role does see other states ("RJ 有多少卖家")."""
    region = REGIONAL_ROLES.get(role)
    if region is None or not sql:
        return None
    try:
        tree = sqlglot.parse_one(sql, dialect="postgres")
    except sqlglot.errors.SqlglotError:
        return None
    if not any(t.name.lower() in RLS_TABLES for t in tree.find_all(exp.Table)):
        return None
    return None if any(c.name.lower() in OPEN_STATE_COLUMNS for c in tree.find_all(exp.Column)) else region


def _add(a: Any, b: Any) -> Any:
    return None if a is None and b is None else (a or 0) + (b or 0)


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)

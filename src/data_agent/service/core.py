"""Shared service layer for the API and the MCP server (stage 4, docs/stage4_plan.md U4 / U6).

One Pipeline per application role, all on one Pools registry (U2), so the same pipeline, guard and
executor serve the CLI, the evaluation, the API and the MCP server (design §1.1). Services add:
- an LLM whose accounting is thread-safe, priced per call (llm.budget) and capped by one service budget for all
  processes and restarts: the ledger meta.llm_spend since SERVICE_BUDGET_SINCE (service.ledger, S4-20;
  S4-5: no off-peak restriction for services, only the cost record and the stage budget);
- run lookup restricted to the caller's role and source (Q4-3).
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from data_agent.agent.pipeline import Pipeline, RunResult, load_catalog
from data_agent.config import APP_ROLES, Settings
from data_agent.db.cancel import CancelToken
from data_agent.db.pool import Pools
from data_agent.llm.budget import BudgetExceeded, Price, Usage, billed_tokens, load_prices, price_for
from data_agent.llm.client import LLMClient, LLMError, LLMResponse, QuotaExhausted
from data_agent.present.conclude import Presenter
from data_agent.schema.glossary import load_glossary
from data_agent.service.ledger import Ledger, LedgerUnavailable, MetaLedger, Refused
from data_agent.trace.recorder import TraceRecorder

log = logging.getLogger("data_agent.service")

DEFAULT_BUDGET_USD = 0.05
DEFAULT_MAX_OUTPUT_TOKENS = 2000    # replies are SQL or a few sentences; bounds the cost of one call
PROMPT_OVERHEAD = 50                # tokens the chat format may add per message
BUDGET_MARK = "service LLM budget reached"
# trace fields an API caller may see (Q4-3: whitelist); everything else stays in meta only
TRACE_FIELDS = {
    "generate": {"input": ["question", "prompt_version"],
                 "output": ["sql", "error_code", "detail", "provider", "response_model", "thinking",
                            "finish_reason", "cost_usd"]},
    "guard": {"input": ["sql"], "output": ["ok", "rule_id", "category", "message", "sql", "rewrites"]},
    "execute": {"input": ["sql"], "output": ["ok", "columns", "row_count", "truncated", "error_class",
                                             "sqlstate", "cached"]},
    "repair": {"input": ["trigger"], "output": ["sql", "error_code", "cost_usd"]},
    "intent_check": {"input": [], "output": ["ok", "missing"]},
    "chart": {"input": [], "output": ["kind", "x", "y", "reason"]},
    "summarize": {"input": ["row_count", "scoped"], "output": ["source", "fallback_reason", "conclusion", "scope_note_added",
                                                                "cost_usd"]},
    "numcheck": {"input": [], "output": ["ok", "unmatched", "unmatched_identifiers"]},
}


class ServiceBudgetExceeded(LLMError):
    """The service budget is spent; raised as an LLMError so the pipeline records an llm_error run."""


def max_call_cost(price: Price, messages: list[dict[str, str]], max_output_tokens: int,
                  at: dt.datetime | None = None) -> float:
    """The most one call can cost: a token is at least one UTF-8 byte, the reply at most max_output_tokens.
    At the rate in force now, or the peak rate when it could change within five minutes."""
    prompt = sum(len(m["content"].encode("utf-8")) + PROMPT_OVERHEAD for m in messages)
    at = at or dt.datetime.now(dt.timezone.utc)
    return max(price.cost(prompt, max_output_tokens, 0, at=t) for t in (at, at + dt.timedelta(minutes=5)))


@dataclass
class ServiceLLM:
    """Thread-safe, priced LLM for services. Every attempt is reserved in the ledger before it is sent and settled
    after it (service.ledger), so all processes together stay within budget_usd. One retry, as a new attempt with its
    own reservation: the inner client must not retry by itself."""
    inner: LLMClient
    budget_usd: float
    ledger: Ledger
    price: Price
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    retries: int = 1
    usage: Usage = field(default_factory=Usage)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def _reserve(self, messages: list[dict[str, str]]) -> tuple[uuid.UUID, float]:
        upper = max_call_cost(self.price, messages, self.max_output_tokens)
        try:
            r = self.ledger.reserve(upper, self.budget_usd, getattr(self.inner, "model", None))
        except LedgerUnavailable as e:
            raise LLMError(str(e)) from None       # fail closed: no accounting, no call
        if isinstance(r, Refused):
            raise ServiceBudgetExceeded(f"{BUDGET_MARK}: ${r.spent:.4f} spent and ${r.in_flight:.4f} reserved of "
                                        f"${self.budget_usd:.2f}, the next call may cost up to ${upper:.4f}")
        return r, upper

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        for attempt in range(self.retries + 1):
            call_id, upper = self._reserve(messages)
            started = dt.datetime.now(dt.timezone.utc)
            try:
                resp = self.inner.complete(messages)
            except LLMError as e:
                self.ledger.settle(call_id, None if e.maybe_billed else 0.0)
                if not e.retryable or attempt == self.retries:
                    raise
            except QuotaExhausted as e:            # HTTP 402 / 429: refused, not charged
                self.ledger.settle(call_id, 0.0)
                if attempt == self.retries:
                    raise LLMError(str(e)) from None
                time.sleep(1.0)
            except BaseException:
                self.ledger.settle(call_id, None)
                raise
            else:
                return self._charge(call_id, upper, resp, started)
        raise AssertionError("unreachable")

    def _charge(self, call_id: uuid.UUID, upper: float, resp: LLMResponse, started: dt.datetime) -> LLMResponse:
        try:
            prompt, output, cached = billed_tokens(resp)
        except BudgetExceeded as e:                # no usable token counts: the reservation stays
            self.ledger.settle(call_id, None)
            raise LLMError(str(e)) from None
        cost = self.price.cost(prompt, output, cached, at=started)
        self.ledger.settle(call_id, cost)
        if cost > upper:
            log.error("call %s cost $%.6f, more than its reservation $%.6f", call_id, cost, upper)
        with self._lock:
            u = self.usage
            u.calls += 1
            u.prompt_tokens += prompt
            u.cached_tokens += cached
            u.output_tokens += output - (resp.reasoning_tokens or 0)
            u.thoughts_tokens += resp.reasoning_tokens or 0
            u.cost_usd += cost
            u.max_call_usd = max(u.max_call_usd, self.price.cost(prompt, output, cached))
        resp.cost_usd = cost
        return resp


def meta_connect(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                           password=settings.password("meta_rw").get(), connect_timeout=5)


def service_llm_or_none(settings: Settings, source: str = "api") -> "ServiceLLM | None":
    """service_llm, or None when no model is configured (e.g. Docker Compose without DEEPSEEK_API_KEY):
    the services then answer questions with 'model unavailable' and still serve everything else."""
    from data_agent.config import ConfigError
    try:
        return service_llm(settings, source)
    except ConfigError:
        return None


def service_llm(settings: Settings, source: str = "api") -> ServiceLLM:
    """The model for services (Q4-10: SERVICE_LLM_PROVIDER, default deepseek, thinking off)."""
    from data_agent.llm.client import OpenAICompatClient
    provider = settings.service_value("SERVICE_LLM_PROVIDER", "deepseek")
    max_out = int(settings.service_value("SERVICE_MAX_OUTPUT_TOKENS", str(DEFAULT_MAX_OUTPUT_TOKENS)))
    client = OpenAICompatClient(settings, provider=provider, timeout_s=30.0, max_retries=0, max_output_tokens=max_out)
    client.thinking = settings.service_value("SERVICE_LLM_THINKING", "off")
    budget = float(settings.service_value("SERVICE_BUDGET_USD", str(DEFAULT_BUDGET_USD)))
    since = settings.service_value("SERVICE_BUDGET_SINCE", dt.date.today().isoformat())
    return ServiceLLM(client, budget, MetaLedger(settings, source=source, since=since),
                      price=price_for(client.model, prices=load_prices()), max_output_tokens=max_out)


class Service:
    """Pipelines per role on shared pools. source: 'api' or 'mcp'. roles: the roles this process serves
    (the MCP server serves exactly one, fixed at start-up)."""

    def __init__(self, settings: Settings, *, source: str, llm: LLMClient | None,
                 roles: tuple[str, ...] = tuple(APP_ROLES), present: bool = True,
                 repair_on_error: bool = True, pools: Pools | None = None, cache: Any = None,
                 glossary: bool = True):
        """glossary: the business glossary, text definitions only, in the SQL prompt (S4-15).
        cache: a cache.result_cache.ResultCache, True (make one from settings) or None (off)."""
        self.settings = settings
        self.source = source
        self.llm = llm
        self.pools = pools or Pools(settings)
        self._own_pools = pools is None
        recorder = TraceRecorder(settings)
        if cache is True:
            from data_agent.cache.result_cache import ResultCache
            cache = ResultCache(settings)
            self._own_cache = True
        else:
            self._own_cache = False
        self.cache = cache or None
        presenter = Presenter(llm) if (present and llm is not None) else None
        self.catalogs = {role: load_catalog(settings, role) for role in roles}
        terms = load_glossary(with_sql=False) if glossary else None
        self.pipelines = {
            role: Pipeline(settings, self.catalogs[role], llm=llm, recorder=recorder, source=source,
                           pools=self.pools, presenter=presenter, cache=self.cache, glossary=terms,
                           repair_on_error=repair_on_error and llm is not None)
            for role in roles}

    def ask(self, question: str, role: str, cancel: CancelToken | None = None) -> RunResult:
        return self.pipelines[role].ask(question, role, cancel=cancel)

    def run_sql(self, sql: str, role: str) -> RunResult:
        return self.pipelines[role].run_sql(sql, role)   # use_guard is always True for services

    def run_record(self, run_id: uuid.UUID, role: str) -> dict[str, Any] | None:
        """The run summary, only for a run of this role and this service's source (else None)."""
        with meta_connect(self.settings) as conn:
            row = conn.execute(
                """SELECT run_id, created_at, source, role, question, status, final_sql, row_count, attempts,
                          repairs_invalidated, cache_hit, prompt_tokens, completion_tokens, latency_ms, error_code
                   FROM meta.query_run WHERE run_id = %s AND role = %s AND source = %s""",
                (run_id, role, self.source)).fetchone()
        if row is None:
            return None
        keys = ["run_id", "created_at", "source", "role", "question", "status", "final_sql", "row_count",
                "attempts", "repairs_invalidated", "cache_hit", "prompt_tokens", "completion_tokens",
                "latency_ms", "error_code"]
        out = dict(zip(keys, row))
        out["run_id"], out["created_at"] = str(out["run_id"]), out["created_at"].isoformat()
        return out

    def run_trace(self, run_id: uuid.UUID, role: str) -> list[dict[str, Any]] | None:
        if self.run_record(run_id, role) is None:
            return None
        with meta_connect(self.settings) as conn:
            rows = conn.execute(
                """SELECT seq, attempt, step_type, input, output, error, duration_ms, tokens
                   FROM meta.trace_step WHERE run_id = %s ORDER BY seq""", (run_id,)).fetchall()
        steps = []
        for seq, attempt, step_type, inp, outp, error, duration_ms, tokens in rows:
            allowed = TRACE_FIELDS.get(step_type, {"input": [], "output": []})
            steps.append({
                "seq": seq, "attempt": attempt, "step": step_type,
                "input": {k: (inp or {}).get(k) for k in allowed["input"] if k in (inp or {})},
                "output": {k: (outp or {}).get(k) for k in allowed["output"] if k in (outp or {})},
                "error": "error" if error else None,     # the database message stays in meta
                "duration_ms": duration_ms, "tokens": tokens})
        return steps

    def close(self) -> None:
        if self._own_cache and self.cache is not None:
            self.cache.close()
        if self._own_pools:
            self.pools.close()


__all__ = ["Service", "ServiceLLM", "ServiceBudgetExceeded", "BudgetExceeded", "service_llm", "service_llm_or_none",
           "max_call_cost", "TRACE_FIELDS"]

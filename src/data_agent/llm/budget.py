"""Spending limits for LLM calls (stage 2, decision S2-16).

Every call is charged from its measured usage at the price in config/llm_prices.yaml:
    input  = prompt tokens - cached tokens, at the input price
    cached = cached tokens, at the cached-input price
    output = candidates + thoughts tokens, at the output price (thinking is billed as output)
Two independent limits: dollars (budget_usd) and number of calls (max_calls). Before each call the guard
checks that the spend so far plus the most expensive call seen so far still fits, so a run stops before
crossing the budget rather than after. BudgetExceeded is not an LLMError: the pipeline does not swallow
it, the runner stops and records a checkpoint (resume continues with the spend carried over).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from data_agent.config import PROJECT_ROOT
from data_agent.llm.client import LLMClient, LLMResponse

PRICES_PATH = PROJECT_ROOT / "config" / "llm_prices.yaml"


class RunPaused(Exception):
    """Stops an evaluation run before the current item (the runner stores a checkpoint). Not an LLMError,
    so the pipeline does not turn it into a per-item failure."""


class BudgetExceeded(RunPaused):
    pass


class QuotaExhausted(RunPaused):
    """The provider kept answering 429 RESOURCE_EXHAUSTED after the retries (stage2_plan T8 c)."""


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cached_input: float

    def cost(self, prompt: int, output: int, cached: int = 0) -> float:
        return ((prompt - cached) * self.input + cached * self.cached_input + output * self.output) / 1_000_000


def load_prices(path: Path = PRICES_PATH) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def price_for(model: str, on: dt.date | None = None, prices: dict[str, Any] | None = None) -> Price:
    prices = prices or load_prices()
    on = on or dt.date.today()
    rows = prices["models"].get(model.removeprefix("models/"))
    if not rows:
        raise KeyError(f"no price for model {model!r} in {PRICES_PATH.name}")
    for r in rows:
        start = dt.date.fromisoformat(str(r["from"]))
        end = dt.date.fromisoformat(str(r["until"])) if r.get("until") else None
        if start <= on and (end is None or on <= end):
            return Price(float(r["input"]), float(r["output"]), float(r.get("cached_input", r["input"])))
    raise KeyError(f"no price for {model!r} on {on}")


def billed_tokens(resp: LLMResponse) -> tuple[int, int, int]:
    """(prompt, output incl. thoughts, cached). Missing counts are an error: the cost would be unknown."""
    if resp.prompt_tokens is None or resp.completion_tokens is None:
        raise BudgetExceeded("usage missing from the LLM response: cannot account for its cost, stopping")
    return resp.prompt_tokens, resp.completion_tokens + (resp.reasoning_tokens or 0), resp.cached_tokens or 0


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0          # candidates only
    thoughts_tokens: int = 0
    cost_usd: float = 0.0
    max_call_usd: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in self.__dict__.items()}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Usage":
        d = d or {}
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


@dataclass
class BudgetedLLM:
    """Wraps an LLM client; charges every call and refuses one that might cross a limit."""
    inner: LLMClient
    price: Price
    budget_usd: float
    max_calls: int
    usage: Usage = field(default_factory=Usage)

    def __getattr__(self, name: str) -> Any:     # provider / model / thinking / temperature for config
        return getattr(self.inner, name)

    def check(self) -> None:
        if self.usage.calls >= self.max_calls:
            raise BudgetExceeded(f"call limit reached ({self.usage.calls} of {self.max_calls})")
        if self.usage.cost_usd + self.usage.max_call_usd > self.budget_usd:
            raise BudgetExceeded(f"budget: spent ${self.usage.cost_usd:.4f}, next call may cost up to "
                                 f"${self.usage.max_call_usd:.4f}, limit ${self.budget_usd:.2f}")

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        self.check()
        u = self.usage
        u.calls += 1                            # counted before the call: failed calls count too
        resp = self.inner.complete(messages)    # an LLMError here has no usage to charge
        prompt, output, cached = billed_tokens(resp)
        cost = self.price.cost(prompt, output, cached)
        u.prompt_tokens += prompt
        u.cached_tokens += cached
        u.output_tokens += resp.completion_tokens or 0
        u.thoughts_tokens += resp.reasoning_tokens or 0
        u.cost_usd += cost
        u.max_call_usd = max(u.max_call_usd, cost)
        resp.cost_usd = cost
        return resp

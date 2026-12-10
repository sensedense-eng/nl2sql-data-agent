"""Spending limits for LLM calls (stage 2, decision S2-16).

Every call is charged from its measured usage at the price in config/llm_prices.yaml:
    input  = prompt tokens - cached tokens, at the input price
    cached = cached tokens, at the cached-input price
    output = visible + reasoning tokens, at the output price (thinking is billed as output). Gemini
             native reports them apart (candidates, thoughts); DeepSeek's completion_tokens already
             contains reasoning_tokens (LLMResponse.output_includes_reasoning), so it is not added twice.
Time-of-day prices (DeepSeek peak / off-peak): a call is charged at the rate of its start time (UTC).
The budget check always assumes the peak rate for the next call, so it stays conservative.
Two independent limits: dollars (budget_usd) and number of calls (max_calls). Before each call the guard
checks that the spend so far plus the most expensive call seen so far still fits, so a run stops before
crossing the budget rather than after. BudgetExceeded is not an LLMError: the pipeline does not swallow
it, the runner stops and records a checkpoint (resume continues with the spend carried over).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from data_agent.config import PROJECT_ROOT
from data_agent.llm.client import LLMClient, LLMResponse, QuotaExhausted, RunPaused  # noqa: F401 (re-export)

PRICES_PATH = PROJECT_ROOT / "config" / "llm_prices.yaml"


class BudgetExceeded(RunPaused):
    pass


class PeakHours(RunPaused):
    """--offpeak-only and the next call would start in (or right before) a peak-price window."""


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens. With `offpeak`, the main rates are the peak rates and apply on weekdays
    (Mon-Fri, UTC) inside `peak_utc` windows ((start_minute, end_minute), end exclusive); every other time
    gets the off-peak rates. Holidays the provider treats as off-peak are charged at peak here: a
    conservative over-estimate, noted in config/llm_prices.yaml."""
    input: float
    output: float
    cached_input: float
    offpeak: "Price | None" = None
    peak_utc: tuple[tuple[int, int], ...] = ()

    def is_peak(self, when: dt.datetime) -> bool:
        when = when.astimezone(dt.timezone.utc)
        m = when.hour * 60 + when.minute
        return when.weekday() < 5 and any(a <= m < b for a, b in self.peak_utc)

    def at(self, when: dt.datetime | None) -> "Price":
        """The rates in force at `when`; None = the peak (highest) rates."""
        if self.offpeak is None or when is None or self.is_peak(when):
            return self
        return self.offpeak

    def cost(self, prompt: int, output: int, cached: int = 0, at: dt.datetime | None = None) -> float:
        p = self.at(at)
        return ((prompt - cached) * p.input + cached * p.cached_input + output * p.output) / 1_000_000

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _window(s: str) -> tuple[int, int]:
    a, b = s.split("-")
    ha, ma = map(int, a.split(":"))
    hb, mb = map(int, b.split(":"))
    return ha * 60 + ma, hb * 60 + mb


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
            off = r.get("offpeak")
            offpeak = (Price(float(off["input"]), float(off["output"]), float(off.get("cached_input", off["input"])))
                       if off else None)
            return Price(float(r["input"]), float(r["output"]), float(r.get("cached_input", r["input"])),
                         offpeak, tuple(_window(w) for w in r.get("peak_utc", ())))
    raise KeyError(f"no price for {model!r} on {on}")


def billed_tokens(resp: LLMResponse) -> tuple[int, int, int]:
    """(prompt, output incl. thoughts, cached). Missing counts are an error: the cost would be unknown."""
    if resp.prompt_tokens is None or resp.completion_tokens is None:
        raise BudgetExceeded("usage missing from the LLM response: cannot account for its cost, stopping")
    if resp.output_includes_reasoning:
        if (resp.reasoning_tokens or 0) > resp.completion_tokens:   # contradicts the documented convention
            raise BudgetExceeded(f"reasoning_tokens {resp.reasoning_tokens} > completion_tokens "
                                 f"{resp.completion_tokens}: billing convention unclear, stopping")
        output = resp.completion_tokens
    else:
        output = resp.completion_tokens + (resp.reasoning_tokens or 0)
    return resp.prompt_tokens, output, resp.cached_tokens or 0


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0          # visible output only (reasoning excluded)
    thoughts_tokens: int = 0
    cost_usd: float = 0.0
    max_call_usd: float = 0.0       # most expensive call so far, priced at the peak rate
    offpeak_calls: int = 0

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
    clock: Any = field(default=lambda: dt.datetime.now(dt.timezone.utc), repr=False)
    # pause before a call that starts in a peak window, or within offpeak_margin of one (S2-21)
    offpeak_only: bool = False
    offpeak_margin: dt.timedelta = dt.timedelta(minutes=2)

    def __post_init__(self) -> None:
        if self.offpeak_only and self.price.offpeak is None:
            raise ValueError("offpeak_only: this model's price has no off-peak rate")

    def __getattr__(self, name: str) -> Any:     # provider / model / thinking / temperature for config
        return getattr(self.inner, name)

    def check(self) -> None:
        if self.offpeak_only:
            now = self.clock()
            if self.price.is_peak(now) or self.price.is_peak(now + self.offpeak_margin):
                raise PeakHours(f"peak-hour window at {now:%Y-%m-%d %H:%M} UTC (or within "
                                f"{self.offpeak_margin}); --offpeak-only: resume in off-peak hours")
        if self.usage.calls >= self.max_calls:
            raise BudgetExceeded(f"call limit reached ({self.usage.calls} of {self.max_calls})")
        if self.usage.cost_usd + self.usage.max_call_usd > self.budget_usd:
            raise BudgetExceeded(f"budget: spent ${self.usage.cost_usd:.4f}, next call may cost up to "
                                 f"${self.usage.max_call_usd:.4f}, limit ${self.budget_usd:.2f}")

    def complete(self, messages: list[dict[str, str]]) -> LLMResponse:
        self.check()
        u = self.usage
        u.calls += 1                            # counted before the call: failed calls count too
        started = self.clock()
        resp = self.inner.complete(messages)    # an LLMError here has no usage to charge
        prompt, output, cached = billed_tokens(resp)
        cost = self.price.cost(prompt, output, cached, at=started)
        reasoning = resp.reasoning_tokens or 0
        u.prompt_tokens += prompt
        u.cached_tokens += cached
        u.output_tokens += output - reasoning
        u.thoughts_tokens += reasoning
        u.cost_usd += cost
        u.max_call_usd = max(u.max_call_usd, self.price.cost(prompt, output, cached))
        u.offpeak_calls += self.price.at(started) is not self.price
        resp.cost_usd = cost
        return resp

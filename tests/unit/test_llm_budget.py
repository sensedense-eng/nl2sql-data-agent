"""Budget guard and price table (decision S2-16): cost from measured usage incl. thinking tokens, stop
before crossing the dollar or call limit, dated prices."""
from __future__ import annotations

import datetime as dt

import pytest

from data_agent.llm.budget import BudgetedLLM, BudgetExceeded, Price, Usage, load_prices, price_for
from data_agent.llm.client import LLMResponse


def resp(prompt=1000, out=100, thoughts=400, cached=0):
    return LLMResponse("```sql\nSELECT 1\n```", "m", "m", "low", provider="x", prompt_tokens=prompt,
                       completion_tokens=out, reasoning_tokens=thoughts, cached_tokens=cached)


class Scripted:
    model, provider, thinking, temperature = "m", "x", "low", None

    def __init__(self, r):
        self.r, self.calls = r, 0

    def complete(self, messages):
        self.calls += 1
        return self.r() if callable(self.r) else self.r


def test_price_table_dates():
    p = load_prices()
    assert p["read_on"] == "2026-12-07"
    assert price_for("gemini-4-hydrogen", dt.date(2026, 12, 7)) == Price(1.50, 7.50, 0.075)
    assert price_for("models/gemini-3.8-flash", dt.date(2026, 12, 31)) == Price(0.75, 3.75, 0.075)
    assert price_for("gemini-3.8-flash", dt.date(2027, 1, 1)) == Price(1.50, 7.50, 0.15)
    with pytest.raises(KeyError):
        price_for("unknown-model")


def test_cost_counts_thinking_as_output_and_cache():
    p = Price(1.50, 7.50, 0.075)
    assert p.cost(1_000_000, 0) == pytest.approx(1.50)
    assert p.cost(1_000_000, 1_000_000, cached=500_000) == pytest.approx(0.75 + 0.0375 + 7.50)
    llm = BudgetedLLM(Scripted(resp(1000, 100, 400, cached=200)), p, 1.0, 10)
    r = llm.complete([])
    assert r.cost_usd == pytest.approx((800 * 1.5 + 200 * 0.075 + 500 * 7.5) / 1e6)
    assert llm.usage.thoughts_tokens == 400 and llm.usage.output_tokens == 100 and llm.usage.calls == 1


def test_stops_before_crossing_budget():
    p = Price(1.0, 1.0, 1.0)
    inner = Scripted(resp(100_000, 0, 0))          # $0.10 per call
    llm = BudgetedLLM(inner, p, 0.35, 100)
    for _ in range(3):
        llm.complete([])
    with pytest.raises(BudgetExceeded, match="budget"):
        llm.complete([])                            # 0.30 + 0.10 > 0.35: refused, never sent
    assert inner.calls == 3 and llm.usage.cost_usd == pytest.approx(0.30)


def test_call_limit_is_second_guard():
    inner = Scripted(resp(10, 1, 0))
    llm = BudgetedLLM(inner, Price(1, 1, 1), 100.0, 2)
    llm.complete([]); llm.complete([])
    with pytest.raises(BudgetExceeded, match="call limit"):
        llm.complete([])
    assert inner.calls == 2


def test_missing_usage_stops():
    llm = BudgetedLLM(Scripted(LLMResponse("x", "m", "m", "low")), Price(1, 1, 1), 1.0, 5)
    with pytest.raises(BudgetExceeded, match="usage missing"):
        llm.complete([])


def test_resume_carries_spend():
    prior = Usage.from_dict({"calls": 2, "cost_usd": 0.3, "max_call_usd": 0.15, "unknown": 1})
    llm = BudgetedLLM(Scripted(resp()), Price(1, 1, 1), 0.4, 10, prior)
    with pytest.raises(BudgetExceeded):
        llm.check()

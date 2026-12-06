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


# --- DeepSeek: peak / off-peak prices and completion_tokens that already contain reasoning (S2-20) ---

def _ds_price():
    from data_agent.llm.budget import load_prices, price_for
    return price_for("deepseek-flash", dt.date(2026, 12, 7), load_prices())


def test_deepseek_price_windows():
    p = _ds_price()
    utc = dt.timezone.utc
    assert (p.input, p.output, p.cached_input) == (0.30, 1.20, 0.006)
    assert p.is_peak(dt.datetime(2026, 12, 7, 1, 0, tzinfo=utc))          # Monday 01:00 UTC
    assert not p.is_peak(dt.datetime(2026, 12, 7, 4, 0, tzinfo=utc))      # window end is exclusive
    assert p.is_peak(dt.datetime(2026, 12, 7, 9, 59, tzinfo=utc))
    assert not p.is_peak(dt.datetime(2026, 12, 7, 12, 0, tzinfo=utc))
    assert not p.is_peak(dt.datetime(2026, 12, 12, 7, 0, tzinfo=utc))     # Saturday
    beijing = dt.timezone(dt.timedelta(hours=8))
    assert p.is_peak(dt.datetime(2026, 12, 7, 15, 0, tzinfo=beijing))     # = 07:00 UTC
    assert p.cost(1_000_000, 0, at=dt.datetime(2026, 12, 7, 12, 0, tzinfo=utc)) == pytest.approx(0.15)
    assert p.cost(1_000_000, 0) == pytest.approx(0.30)                     # no time: peak, conservative


def test_deepseek_reasoning_not_billed_twice():
    from data_agent.llm.budget import billed_tokens
    r = LLMResponse(text="x", request_model="m", response_model="m", thinking="high", prompt_tokens=1000,
                    completion_tokens=500, reasoning_tokens=450, cached_tokens=200, output_includes_reasoning=True)
    assert billed_tokens(r) == (1000, 500, 200)
    r.reasoning_tokens = 600            # contradicts the convention: stop rather than guess
    with pytest.raises(BudgetExceeded):
        billed_tokens(r)


def test_budgeted_deepseek_offpeak_charge_and_peak_reserve():
    from data_agent.llm.budget import BudgetedLLM

    class Inner:
        def complete(self, messages):
            return LLMResponse(text="x", request_model="m", response_model="m", thinking="off",
                               prompt_tokens=1_000_000, completion_tokens=0, reasoning_tokens=0,
                               output_includes_reasoning=True)
    clock = lambda: dt.datetime(2026, 12, 12, 7, 0, tzinfo=dt.timezone.utc)   # Saturday: off-peak
    llm = BudgetedLLM(Inner(), _ds_price(), budget_usd=0.5, max_calls=10, clock=clock)
    llm.complete([{"role": "user", "content": "q"}])
    assert llm.usage.cost_usd == pytest.approx(0.15) and llm.usage.offpeak_calls == 1
    assert llm.usage.max_call_usd == pytest.approx(0.30)       # the reserve for the next call is peak
    llm.complete([{"role": "user", "content": "q"}])           # 0.15 + 0.30 <= 0.5
    with pytest.raises(BudgetExceeded):                         # 0.30 + 0.30 > 0.5
        llm.complete([{"role": "user", "content": "q"}])


# --- --offpeak-only (S2-21) ---

def _inner():
    class Inner:
        calls = 0

        def complete(self, messages):
            Inner.calls += 1
            return LLMResponse(text="x", request_model="m", response_model="m", thinking="high",
                               prompt_tokens=10, completion_tokens=5, output_includes_reasoning=True)
    return Inner()


@pytest.mark.parametrize("when,paused", [
    (dt.datetime(2026, 12, 7, 0, 30), False),      # Monday 08:30 Beijing: off-peak
    (dt.datetime(2026, 12, 7, 0, 59), True),       # one minute before 01:00 UTC: inside the 2 min margin
    (dt.datetime(2026, 12, 7, 2, 0), True),        # peak
    (dt.datetime(2026, 12, 7, 4, 0), False),       # between the two windows
    (dt.datetime(2026, 12, 12, 7, 0), False),      # Saturday
])
def test_offpeak_only_pauses_in_peak(when, paused):
    from data_agent.llm.budget import BudgetedLLM, PeakHours, RunPaused
    inner = _inner()
    llm = BudgetedLLM(inner, _ds_price(), 1.0, 10, offpeak_only=True,
                      clock=lambda: when.replace(tzinfo=dt.timezone.utc))
    if paused:
        with pytest.raises(PeakHours) as e:
            llm.complete([{"role": "user", "content": "q"}])
        assert isinstance(e.value, RunPaused) and inner.calls == 0 and llm.usage.calls == 0
    else:
        llm.complete([{"role": "user", "content": "q"}])
        assert inner.calls == 1


def test_offpeak_only_needs_an_offpeak_price():
    from data_agent.llm.budget import BudgetedLLM
    with pytest.raises(ValueError, match="off-peak"):
        BudgetedLLM(_inner(), Price(1, 1, 1), 1.0, 10, offpeak_only=True)

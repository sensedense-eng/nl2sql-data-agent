"""S4-20: the service budget reserves the most a call can cost before it is sent and settles it afterwards."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest

from data_agent.llm.budget import Price
from data_agent.llm.client import LLMError, LLMResponse, QuotaExhausted
from data_agent.service.core import BUDGET_MARK, ServiceBudgetExceeded, ServiceLLM, max_call_cost
from data_agent.service.ledger import LedgerUnavailable, Refused

PRICE = Price(1.0, 2.0, 0.1)
MSG = [{"role": "user", "content": "订单数是多少？"}]


class MemoryLedger:
    def __init__(self, fail: bool = False):
        self.calls, self.log, self.fail = {}, [], fail

    def reserve(self, upper, budget, model):
        if self.fail:
            raise LedgerUnavailable("budget ledger unavailable")
        used = sum(self.calls.values())
        if used + upper > budget:
            return Refused(used, 0.0)
        i = uuid.uuid4()
        self.calls[i] = upper
        self.log.append("reserve")
        return i

    def settle(self, call_id, cost):
        self.log.append(("settle", cost))
        if cost is not None:
            self.calls[call_id] = cost


class Inner:
    model = "m"

    def __init__(self, *outcomes):
        self.outcomes, self.sent = list(outcomes), 0

    def complete(self, messages):
        self.sent += 1
        o = self.outcomes.pop(0)
        if isinstance(o, BaseException):
            raise o
        return LLMResponse(text=o, request_model="m", response_model="m", thinking="off", prompt_tokens=10,
                           completion_tokens=5)


def llm(inner, ledger, budget=1.0, **kw):
    return ServiceLLM(inner, budget, ledger, PRICE, **kw)


def test_reserved_before_the_call_and_settled_at_the_measured_cost():
    led = MemoryLedger()
    r = llm(Inner("a"), led).complete(MSG)
    assert r.cost_usd == pytest.approx(20e-6)
    assert led.log == ["reserve", ("settle", r.cost_usd)] and sum(led.calls.values()) == pytest.approx(20e-6)


def test_no_call_is_sent_when_its_upper_bound_does_not_fit():
    led, inner = MemoryLedger(), Inner("a")
    upper = max_call_cost(PRICE, MSG, 2000)
    with pytest.raises(ServiceBudgetExceeded) as e:
        llm(inner, led, budget=upper * 0.99).complete(MSG)
    assert isinstance(e.value, LLMError) and BUDGET_MARK in str(e.value) and inner.sent == 0
    llm(inner, led, budget=upper).complete(MSG)      # exactly fits
    assert inner.sent == 1


def test_no_call_without_the_ledger():
    inner = Inner("a")
    with pytest.raises(LLMError):
        llm(inner, MemoryLedger(fail=True)).complete(MSG)
    assert inner.sent == 0


def test_unknown_cost_keeps_the_reservation_and_a_retry_reserves_again():
    led, upper = MemoryLedger(), max_call_cost(PRICE, MSG, 2000)
    r = llm(Inner(LLMError("timeout", retryable=True, maybe_billed=True), "a"), led).complete(MSG)
    assert led.log == ["reserve", ("settle", None), "reserve", ("settle", r.cost_usd)]
    assert sum(led.calls.values()) == pytest.approx(upper + r.cost_usd)


def test_refused_requests_are_free():
    led = MemoryLedger()
    with pytest.raises(LLMError):
        llm(Inner(LLMError("HTTP 400")), led).complete(MSG)
    assert led.log == ["reserve", ("settle", 0.0)]


def test_quota_exhausted_becomes_an_llm_error_after_the_retry():
    led = MemoryLedger()
    with pytest.raises(LLMError):
        llm(Inner(QuotaExhausted("HTTP 402"), QuotaExhausted("HTTP 402")), led).complete(MSG)
    assert sum(led.calls.values()) == 0


def test_missing_usage_and_crash_keep_the_reservation():
    class NoUsage(Inner):
        def complete(self, messages):
            r = super().complete(messages)
            r.prompt_tokens = None
            return r
    for inner, exc in ((NoUsage("a"), LLMError), (Inner(KeyboardInterrupt()), KeyboardInterrupt)):
        led = MemoryLedger()
        with pytest.raises(exc):
            llm(inner, led).complete(MSG)
        assert led.log == ["reserve", ("settle", None)]


def test_upper_bound_counts_bytes_and_the_higher_rate_near_a_price_change():
    p = Price(2.0, 4.0, 0.1, offpeak=Price(1.0, 2.0, 0.1), peak_utc=((60, 240),))
    monday = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
    msg = [{"role": "user", "content": "单" * 10 + "🙂"}]            # 34 bytes + 50 overhead
    assert max_call_cost(p, msg, 100, monday) == pytest.approx((84 * 1 + 100 * 2) / 1e6)
    assert max_call_cost(p, msg, 100, monday + dt.timedelta(minutes=57)) == pytest.approx((84 * 2 + 100 * 4) / 1e6)
    assert max_call_cost(p, msg, 100, monday + dt.timedelta(minutes=239)) == pytest.approx((84 * 2 + 100 * 4) / 1e6)

"""ex_official reproduces the official BIRD mini-dev rule; score() maps executions to outcomes (T5)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from data_agent.bird.ex import OUTCOMES, ex_official, score
from data_agent.db.executor import ExecResult


@pytest.mark.parametrize("gold,pred,expected", [
    ([(1,), (2,)], [(2,), (1,)], True),                   # order ignored
    ([(1,)], [(1,), (1,)], True),                         # duplicates ignored
    ([(1, 2)], [(2, 1)], False),                          # column order matters
    ([(None,)], [(None,)], True),
    ([], [], True),
    ([(1,)], [], False),
    ([(True,)], [(1,)], True),                            # Python equality, as in the official code
    ([(1,)], [(1.0,)], True),
    ([(Decimal("1.5"),)], [(1.5,)], True),
    ([(0.3,)], [(0.1 + 0.2,)], False),                    # no rounding
    ([(Decimal("0.1"),)], [(0.1,)], False),
    ([("a",)], [("A",)], False),
    ([([1, 2],)], [([1, 2],)], False),                    # unhashable -> 0, like the official catch-all
])
def test_ex_official(gold, pred, expected):
    assert ex_official(gold, pred) is expected


def ok(rows, truncated=False):
    return ExecResult(True, columns=["c"] * (len(rows[0]) if rows else 1), rows=rows, truncated=truncated)


def err(cls):
    return ExecResult(False, error_class=cls)


def test_match_scores_all_three():
    s = score(ok([(1,), (1,)]), ok([(1,)]))
    assert (s.outcome, s.ex_official, s.ex_set, s.ex_multiset) == ("ok", True, True, False)


def test_rounding_differs_from_official():
    s = score(ok([(0.3,)]), ok([(0.1 + 0.2,)]))
    assert not s.ex_official and s.ex_set


@pytest.mark.parametrize("gold,pred,outcome", [
    (err("timeout"), ok([(1,)]), "gold_timeout"),
    (err("syntax"), ok([(1,)]), "gold_error"),
    (ok([(1,)], truncated=True), ok([(1,)]), "gold_truncated"),
    (ok([(1,)]), None, "pred_rejected"),
    (ok([(1,)]), err("timeout"), "pred_timeout"),
    (ok([(1,)]), err("undefined_object"), "pred_error"),
    (ok([(1,)]), ok([(1,)], truncated=True), "pred_truncated"),   # truncated pred is wrong even if equal
])
def test_failures_score_zero(gold, pred, outcome):
    s = score(gold, pred)
    assert s.outcome == outcome and not (s.ex_official or s.ex_set or s.ex_multiset)
    assert s.gold_failed == outcome.startswith("gold_")
    assert outcome in OUTCOMES

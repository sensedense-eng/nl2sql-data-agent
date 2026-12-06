"""Execution accuracy for BIRD (task T5).

ex_official reproduces the official mini-dev evaluator (bird_notes section 5): the raw driver rows
compared with set(pred) == set(gold). Consequences, all deliberate:
- row order and duplicate rows are ignored; column order is not (rows are tuples);
- no float rounding (0.1 + 0.2 != 0.3); Python equality across types (True == 1 == 1.0 == Decimal(1));
- None equals None; an empty result equals an empty result;
- an unhashable value (an array or json column) makes the comparison raise: scored 0, as the official
  code's catch-all does;
- a gold failure (error or timeout) scores 0 for the item, whatever the prediction (headline rule).
Additional, ours: ex_set / ex_multiset on golden.normalize (floats to 6 decimals, booleans tagged), and
an outcome category per item. A truncated prediction (more than the evaluation LIMIT rows) is wrong
(decision S2-11): its rows are not compared.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from data_agent.db.executor import ExecResult
from data_agent.evaluation.golden import compare

# precedence: gold failures first (they decide the secondary score), then why the prediction failed
OUTCOMES = ("gold_timeout", "gold_error", "gold_truncated", "pred_rejected", "pred_timeout", "pred_error",
            "pred_truncated", "ok")
GOLD_FAILURES = frozenset({"gold_timeout", "gold_error", "gold_truncated"})


@dataclass(frozen=True)
class Score:
    outcome: str
    ex_official: bool
    ex_set: bool = False
    ex_multiset: bool = False

    @property
    def gold_failed(self) -> bool:
        return self.outcome in GOLD_FAILURES


def ex_official(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]]) -> bool:
    try:
        return set(map(tuple, pred)) == set(map(tuple, gold))
    except TypeError:          # unhashable value in a row
        return False


def _failure(r: ExecResult, side: str) -> str | None:
    if r.ok:
        return f"{side}_truncated" if r.truncated else None
    return f"{side}_timeout" if r.error_class == "timeout" else f"{side}_error"


def score(gold: ExecResult, pred: ExecResult | None) -> Score:
    """pred None means the guard rejected the prediction, so it was never executed."""
    failed = _failure(gold, "gold")
    if failed:
        return Score(failed, False)
    if pred is None:
        return Score("pred_rejected", False)
    failed = _failure(pred, "pred")
    if failed:
        return Score(failed, False)
    m = compare(gold.rows, pred.rows)
    return Score("ok", ex_official(gold.rows, pred.rows), m.ex_set, m.ex_multiset)

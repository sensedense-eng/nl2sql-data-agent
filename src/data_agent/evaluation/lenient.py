"""Lenient result comparison: the main metric of the colloquial golden set (F3, decision S4-13).

The colloquial questions do not say how to round, how to write a month or in which order to put the columns, so
strict EX would score those choices as errors. Rules (the owner's, 2026-12-12):
    numbers          rounded half-up to the precision of the gold column (most decimals seen in it), then compared
    dates            a date and a midnight timestamp are the same day
    months           gold column of 'YYYY-MM': first-of-month dates, 'YYYY-M', 'YYYY/MM', '2017年1月', 201701, and
                     a bare month number when the gold column lies in one year, all read as 'YYYY-MM'
    quarters         gold column named *quarter* holding 1..4: 'Q1', '2018-Q1', '第1季度', first-of-quarter dates
                     (the prediction must not mix years)
    columns          any order, matched by value; the number of columns must be equal
    row order        counts only for items marked order_matters: the question itself asks for a ranking, a top N or
                     a sort order (owner's change 2026-12-12, after the first results). The first rule, row order
                     counts whenever gold_sql has an outermost ORDER BY, is still recorded (lenient_gold_order).
    duplicates       count (rows are compared as a list or a multiset, never as a set)
Everything else is compared as strictly as in golden.compare: text exactly, booleans never equal numbers or text.

diagnose() explains a lenient failure without changing any score: the smallest set of RELAXATIONS (fixed before
the first run) under which the rows would match. Such an answer has the right data in another output form. No such
set means the metric definition or the logic is wrong.
"""
from __future__ import annotations

import datetime as dt
import decimal
import itertools
import re
from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterator, Sequence

import sqlglot

Vector = tuple[Any, ...]

ROW_ORDER, EXTRA_COLUMNS, MISSING_COLUMNS, PERCENT, COARSER, LABELS = (
    "row_order", "extra_columns", "missing_columns", "percent_scale", "coarser_rounding", "boolean_labels")
RELAXATIONS = {
    ROW_ORDER: "only the row order differs",
    EXTRA_COLUMNS: "all gold columns are there, plus others",
    MISSING_COLUMNS: "every column given is right, but gold columns are missing",
    PERCENT: "a ratio written as a percentage (x 100)",
    COARSER: "rounded to fewer decimals than gold (at least one)",
    LABELS: "a true/false column written as two other values",
}

# classification of one answer
RIGHT, FORMAT, FORM, LOGIC = "right", "format", "output_form", "logic"


def has_order_by(sql: str) -> bool:
    """Outermost ORDER BY only: one inside a window function or a subquery does not order the result."""
    return sqlglot.parse_one(sql, read="postgres").args.get("order") is not None


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def _dec(v: Any) -> Decimal | None:
    d = v if isinstance(v, Decimal) else Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
    return d if d.is_finite() else None


def _places(values: Sequence[Any]) -> int:
    """Most decimals written in the column (trailing zeros of a numeric count: 12.50 has 2)."""
    out = 0
    for v in values:
        if _is_num(v) and (d := _dec(v)) is not None:
            if isinstance(v, float):
                d = d.normalize()
            out = max(out, -int(d.as_tuple().exponent))
    return out


def _round(d: Decimal, places: int) -> Decimal:
    with decimal.localcontext() as ctx:
        ctx.prec = 60
        return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) + 0   # + 0: no negative zero


# ------------------------------------------------------------------------------------------- column kinds
NUM, MONTH, QUARTER, DATE, BOOL, OTHER = "num", "month", "quarter", "date", "bool", "other"
_GOLD_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_MONTH_TEXT = re.compile(r"(\d{4})\s*[-/.年]?\s*(\d{1,2})\s*月?(?:[-/.]0?1(?:[ T]00:00(?::00)?)?)?")
_QUARTER_TEXT = re.compile(r"(?:(\d{4})\s*[-/ 年]?\s*)?(?:Q|第)?\s*([1-4])\s*(?:季度|季)?", re.I)


def _kind(name: str, values: Sequence[Any]) -> str:
    vals = [v for v in values if v is not None]
    if vals and all(isinstance(v, bool) for v in vals):
        return BOOL
    if vals and all(_is_num(v) for v in vals):
        if "quarter" in name.lower() and all(v in (1, 2, 3, 4) for v in vals):
            return QUARTER
        return NUM
    if vals and all(isinstance(v, str) and _GOLD_MONTH.fullmatch(v) for v in vals):
        return MONTH
    if vals and all(isinstance(v, dt.date) for v in vals):      # datetime is a date
        return DATE
    return OTHER


def _whole(v: Any) -> int | None:
    if not _is_num(v) or (d := _dec(v)) is None or d != d.to_integral_value():
        return None
    return int(d)


def _day(v: Any) -> dt.date | None:
    """The day of a date or midnight timestamp."""
    if isinstance(v, dt.datetime):
        return v.date() if v.time() == dt.time() else None
    return v if isinstance(v, dt.date) else None


def _month(v: Any, only_year: str | None) -> str | None:
    if (d := _day(v)) is not None:
        return f"{d:%Y-%m}" if d.day == 1 else None
    if (n := _whole(v)) is not None:
        if 1 <= n <= 12 and only_year:
            return f"{only_year}-{n:02d}"
        v = str(n) if 100001 <= n <= 999912 else ""
    m = _MONTH_TEXT.fullmatch(v.strip()) if isinstance(v, str) else None
    return f"{m[1]}-{int(m[2]):02d}" if m and 1 <= int(m[2]) <= 12 else None


def _quarter(v: Any) -> tuple[str | None, int] | None:
    """(year if written, quarter)."""
    if (d := _day(v)) is not None:
        return (str(d.year), (d.month - 1) // 3 + 1) if d.day == 1 and d.month in (1, 4, 7, 10) else None
    if (n := _whole(v)) is not None:
        return (None, n) if 1 <= n <= 4 else None
    m = _QUARTER_TEXT.fullmatch(v.strip()) if isinstance(v, str) else None
    return (m[1], int(m[2])) if m else None


def _plain(v: Any) -> Any:
    """Anything not covered by a kind: the value itself, tagged so that types never mix."""
    if v is None:
        return None
    if isinstance(v, bool):
        return ("bool", v)
    if _is_num(v):
        d = _dec(v)
        return ("num", _round(d, 6) if d is not None else str(v))
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return ("time", v.isoformat())
    return v


# ------------------------------------------------------------------------------------- one pair of columns
def _pairs(name: str, gold: Vector, pred: Vector, relax: frozenset[str]) -> Iterator[tuple[Vector, Vector]]:
    """Comparable forms (gold', pred') of a gold and a predicted column; none when they cannot correspond."""
    kind = _kind(name, gold)
    if kind == NUM:
        if not all(v is None or (_is_num(v) and _dec(v) is not None) for v in (*gold, *pred)):
            return
        places, own = _places(gold), _places(pred)
        for scale in (0, 2) if PERCENT in relax and places > 0 else (0,):
            for p in {places, min(places, own + scale)} if COARSER in relax and own > 0 else {places}:
                yield (tuple(v if v is None else _round(_dec(v), p) for v in gold),            # type: ignore[arg-type]
                       tuple(v if v is None else _round(_dec(v).scaleb(-scale), p) for v in pred))  # type: ignore
    elif kind == MONTH:
        years = {v[:4] for v in gold if v is not None}
        only = next(iter(years)) if len(years) == 1 else None
        conv = tuple(None if v is None else _month(v, only) for v in pred)
        if all(c is not None or v is None for c, v in zip(conv, pred)):
            yield gold, conv
    elif kind == QUARTER:
        qs = [None if v is None else _quarter(v) for v in pred]
        if all(q is not None or v is None for q, v in zip(qs, pred)) and len({q[0] for q in qs if q}) <= 1:
            yield tuple(v if v is None else int(v) for v in gold), tuple(q[1] if q else None for q in qs)
    elif kind == DATE:
        def day(v: Any) -> Any:
            if isinstance(v, str):
                try:
                    v = dt.datetime.fromisoformat(v)
                except ValueError:
                    return v
            return _day(v) or _plain(v)
        yield tuple(day(v) for v in gold), tuple(day(v) for v in pred)
    else:
        yield tuple(_plain(v) for v in gold), tuple(_plain(v) for v in pred)
        if kind == BOOL and LABELS in relax and not any(isinstance(v, bool) for v in pred):
            labels = list(dict.fromkeys(v for v in pred))
            if len(labels) == 2:
                for a, b in (labels, labels[::-1]):
                    yield gold, tuple(v == a for v in pred)


# ---------------------------------------------------------------------------------------------- whole result
def _match(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]], columns: Sequence[str], *,
           ordered: bool, relax: frozenset[str] = frozenset()) -> bool:
    if len(gold) != len(pred):
        return False
    if not gold:
        return True
    n_gold, n_pred = len(gold[0]), len(pred[0])
    if (n_pred > n_gold and EXTRA_COLUMNS not in relax) or (n_pred < n_gold and MISSING_COLUMNS not in relax):
        return False
    ordered = ordered and ROW_ORDER not in relax
    g_cols, p_cols = list(zip(*gold)), list(zip(*pred))

    def fits(a: Vector, b: Vector) -> bool:
        return a == b if ordered else Counter(a) == Counter(b)

    options: dict[tuple[int, int], list[tuple[Vector, Vector]]] = {}
    for g, p in itertools.product(range(n_gold), range(n_pred)):
        options[g, p] = [o for o in _pairs(columns[g], g_cols[g], p_cols[p], relax) if fits(*o)]
    swap = n_pred < n_gold          # assign each column of the narrower side to its own column of the wider one
    narrow, wide = (n_pred, n_gold) if swap else (n_gold, n_pred)

    def assign(i: int, used: frozenset[int], chosen: tuple[tuple[Vector, Vector], ...]) -> bool:
        if i == narrow:      # columns agree one by one; unordered rows must also agree as whole rows
            return ordered or Counter(zip(*(a for a, _ in chosen))) == Counter(zip(*(b for _, b in chosen)))
        return any(assign(i + 1, used | {j}, (*chosen, o))
                   for j in range(wide) if j not in used for o in options[(j, i) if swap else (i, j)])

    return assign(0, frozenset(), ())


def lenient_match(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]], columns: Sequence[str], *,
                  ordered: bool) -> bool:
    """columns: the gold column names (only used to recognise a quarter column)."""
    return _match(gold, pred, columns, ordered=ordered)


def diagnose(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]], columns: Sequence[str], *,
             ordered: bool) -> tuple[str, ...] | None:
    """Smallest set of relaxations that makes the rows match; None when there is none."""
    for size in range(1, len(RELAXATIONS) + 1):
        for combo in itertools.combinations(RELAXATIONS, size):
            if _match(gold, pred, columns, ordered=ordered, relax=frozenset(combo)):
                return combo
    return None


@dataclass(frozen=True)
class Lenient:
    correct: bool
    label: str                        # right / format / output_form / logic
    why: tuple[str, ...] = ()         # relaxations, for output_form
    gold_order: bool = False          # correct under the first row order rule

    def as_dict(self) -> dict[str, Any]:
        return {"lenient": self.correct, "error_type": self.label, "why": list(self.why),
                "lenient_gold_order": self.gold_order}


NO_RESULT = Lenient(False, LOGIC)


def score(gold: Sequence[Sequence[Any]], pred: Sequence[Sequence[Any]], columns: Sequence[str], gold_sql: str,
          *, order_matters: bool, strict: bool) -> Lenient:
    """strict: the strict EX (golden.compare ex_set) of the same answer.
    format: strict wrong, lenient right. output_form / logic: lenient wrong (see diagnose)."""
    first = lenient_match(gold, pred, columns, ordered=has_order_by(gold_sql))
    if lenient_match(gold, pred, columns, ordered=order_matters):
        return Lenient(True, RIGHT if strict else FORMAT, gold_order=first)
    why = diagnose(gold, pred, columns, ordered=order_matters)
    return Lenient(False, FORM, why, first) if why else Lenient(False, LOGIC, gold_order=first)

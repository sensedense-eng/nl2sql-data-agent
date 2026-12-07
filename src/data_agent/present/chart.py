"""Chart choice by rules (no LLM).

    0 rows                                   -> none   (nothing to draw)
    1 row x 1 numeric column                 -> number (show the value only)
    a time column + numeric column(s), >= 2  -> line   (x = time, y = numbers, sorted by time)
    a category column + numeric column(s),
      2..MAX_BARS rows                       -> bar
    anything else                            -> table

Column kinds come from the values (the executor returns names and Python values, not SQL types):
number = int / float / Decimal (not bool); time = date / datetime, text like 2017, 2017-01, 2017-01-31,
or an integer column whose name says year / month (年 / 月); text otherwise. NULLs are ignored for typing.
The table is always shown as well; the spec only says which chart to add.
"""
from __future__ import annotations

import datetime as dt
import decimal
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

MAX_BARS = 30
MAX_SERIES = 3
_TIME_TEXT = re.compile(r"^\d{4}(-\d{1,2}(-\d{1,2}([ T].*)?)?)?$")
_TIME_NAME = re.compile(r"(year|month|date|day|week|quarter|年|月|日|周|季)", re.I)

NUMBER, TIME, TEXT, EMPTY = "number", "time", "text", "empty"


@dataclass
class ChartSpec:
    kind: str                      # none / number / line / bar / table
    x: str | None = None
    y: list[str] = field(default_factory=list)
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool)


def column_kind(name: str, values: Sequence[Any]) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return EMPTY
    if all(isinstance(v, (dt.date, dt.datetime)) for v in vals):
        return TIME
    if all(isinstance(v, str) and _TIME_TEXT.match(v.strip()) for v in vals):
        return TIME
    if all(_is_number(v) for v in vals):
        if _TIME_NAME.search(name) and all(isinstance(v, int) for v in vals):
            return TIME
        return NUMBER
    return TEXT


def choose_chart(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> ChartSpec:
    if not rows:
        return ChartSpec("none", reason="no rows")
    kinds = [column_kind(c, [r[i] for r in rows]) for i, c in enumerate(columns)]
    nums = [c for c, k in zip(columns, kinds) if k == NUMBER]
    if len(rows) == 1:
        if len(columns) == 1 and nums:
            return ChartSpec("number", y=nums, reason="single value")
        return ChartSpec("table", reason="single row")
    times = [c for c, k in zip(columns, kinds) if k == TIME]
    if times and nums:
        ys = [c for c in nums if c != times[0]][:MAX_SERIES]
        if ys:
            return ChartSpec("line", x=times[0], y=ys, reason="time column with numbers")
    texts = [c for c, k in zip(columns, kinds) if k == TEXT]
    if texts and nums:
        if len(rows) > MAX_BARS:
            return ChartSpec("table", reason=f"more than {MAX_BARS} categories")
        return ChartSpec("bar", x=texts[0], y=nums[:MAX_SERIES], reason="category column with numbers")
    return ChartSpec("table", reason="no chart rule applies")

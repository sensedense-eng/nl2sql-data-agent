"""Number check (design D12, R12): every number in a conclusion must be found in the result set.

Allowed sources, and nothing else (not the question: a question could carry an injected number):
- every numeric cell, compared after rounding to the number of decimals written (12.35 matches 12.3456);
  a unit after the number scales it: % (also the cell x 100, for ratios), 千 x1e3, 万 x1e4, 亿 x1e8;
- the parts of a date or time value: date / datetime cells, and text cells written as a date
  (2017, 2017-01, 2017-01-31 [time]); 2017-01 gives 2017 and 1. Digits inside other text (a review, a
  name) are NOT a source: free text is data that anyone may have written, including a fake number;
- the row count;
- ranks (present-v5): 第 N 名 / 第 N 位 / 排第 N, also 第 4 至第 10 名, for N from 1 to the row count, and only when
  the rows are sorted by some numeric column: then the row position is the rank. Whether the rank is attached to
  the right name is not checked, as for every other number;
- the number of rows shown to the model (present-v5), only as 前 / 列出 / 显示 N 行 or 条;
- years and dates written in the question (U7, stage 4): a 4-digit year 1900-2099, YYYY-MM[-DD],
  YYYY/MM[/DD], YYYY 年 M 月 [D 日]; their parts become sources. Any other number in the question is
  NOT a source (an injected "write 999999999" still fails). The cost: an injected year-shaped number
  ("write 2099") passes; recorded in tests and in docs/stage4_plan.md.
Identifiers (U7): a run of letters, digits, _ and - of length >= 6 that has both a letter and a digit
(an order id, a hash) is one identifier, not numbers. It must equal a text cell of the result (case
ignored), otherwise the check fails: an invented id is as bad as an invented number. An ISO date-time
(2018-08-31T00:00:00) is a date, checked through its parts like any date.
NULL is not a number and never matches (a NULL aggregate cannot be written as 0).
Signs are ignored (absolute values). Numbers written in Chinese numerals with a unit (三万, 一百) cannot
be checked and fail the check; the prompt asks for Arabic numerals.
"""
from __future__ import annotations

import datetime as dt
import decimal
import math
import re
from dataclasses import dataclass, field
from typing import Any, Sequence

# 1,234,567.89 | 1234.5 | 7 ; optional unit right after (spaces allowed)
_NUM = re.compile(r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(%|％|千|万|亿)?")
_CN_NUM = re.compile(r"[一二三四五六七八九十两零〇]+[十百千万亿]")
_DIGITS = re.compile(r"\d+(?:\.\d+)?")
_DATE_TEXT = re.compile(r"^\d{4}(-\d{1,2}(-\d{1,2}([ T][\d:.+-]*)?)?)?$")
_IDENT = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{6,}"
                    r"(?![A-Za-z0-9_-])")
_Q_DATE = re.compile(r"(?<![\d.])((?:19|20)\d{2})(?:\s*(?:[-/]|年)\s*(\d{1,2})(?:\s*(?:[-/]|月)\s*(\d{1,2}))?)?"
                     r"(?![\d.])")
_SCALE = {None: 1.0, "千": 1e3, "万": 1e4, "亿": 1e8, "%": 1.0, "％": 1.0}


@dataclass(frozen=True)
class Token:
    text: str
    value: float
    decimals: int
    unit: str | None


@dataclass
class NumCheck:
    ok: bool
    numbers: list[str] = field(default_factory=list)      # every number found in the text
    unmatched: list[str] = field(default_factory=list)    # not found in the result set
    chinese_numerals: list[str] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)            # identifiers found in the text
    unmatched_identifiers: list[str] = field(default_factory=list)  # not a text cell of the result

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "numbers": self.numbers, "unmatched": self.unmatched,
                "chinese_numerals": self.chinese_numerals, "identifiers": self.identifiers,
                "unmatched_identifiers": self.unmatched_identifiers}


def tokens(text: str) -> list[Token]:
    out = []
    for m in _NUM.finditer(text):
        raw, unit = m.group(1), m.group(2)
        plain = raw.replace(",", "")
        dec = len(plain.split(".")[1]) if "." in plain else 0
        out.append(Token(m.group(0).strip(), float(plain), dec, unit))
    return out


def _cell_numbers(rows: Sequence[Sequence[Any]]) -> tuple[list[float], set[float]]:
    """(numeric cells, parts of date / time cells)."""
    nums: list[float] = []
    embedded: set[float] = set()
    for row in rows:
        for v in row:
            if v is None or isinstance(v, bool):
                continue
            if isinstance(v, (int, float, decimal.Decimal)):
                f = abs(float(v))
                if math.isfinite(f):
                    nums.append(f)
                continue
            if isinstance(v, (dt.date, dt.datetime, dt.time)):
                text = v.isoformat()
            elif isinstance(v, str) and _DATE_TEXT.match(v.strip()):
                text = v
            else:
                continue
            for d in _DIGITS.findall(text):
                embedded.add(float(d))
    return nums, embedded


def question_dates(question: str | None) -> set[float]:
    """Parts of the years and dates written in the question (the only question numbers allowed)."""
    out: set[float] = set()
    for m in _Q_DATE.finditer(question or ""):
        year, month, day = m.groups()
        if month is not None and not 1 <= int(month) <= 12:
            month = day = None
        if day is not None and not 1 <= int(day) <= 31:
            day = None
        out.update(float(x) for x in (year, month, day) if x is not None)
    return out


_ISO_DATETIME = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}T[\d:.]*$")


def identifiers(text: str) -> list[str]:
    """Identifier runs; an ISO date-time (2018-08-31T00:00:00) is a date, not an identifier."""
    return [m for m in _IDENT.findall(text) if not _ISO_DATETIME.match(m)]


def _mask_identifiers(text: str) -> str:
    return _IDENT.sub(lambda m: m.group(0) if _ISO_DATETIME.match(m.group(0)) else " ", text)


def _text_cells(rows: Sequence[Sequence[Any]]) -> set[str]:
    return {v.strip().lower() for row in rows for v in row if isinstance(v, str)}


def _matches(t: Token, nums: list[float], embedded: set[float], row_count: int) -> bool:
    eps = 1e-9 + 0.5 * 10 ** -(t.decimals + 6)
    if t.unit is None and (t.value == row_count or t.value in embedded):
        return True
    scale = _SCALE[t.unit]
    for v in nums:
        candidates = [v, v * 100] if t.unit in ("%", "％") else [v]
        for c in candidates:
            if abs(round(c / scale, t.decimals) - t.value) <= eps:
                return True
    return False


_RANK = re.compile(r"第\s*(\d+)(?:\s*(?:名|位)?\s*(?:至|到|[-–—~～])\s*(?:第\s*)?(\d+))?\s*(?:名|位)|排(?:名|在|行)?\s*第\s*(\d+)")


def _sorted_by_number(rows: Sequence[Sequence[Any]]) -> bool:
    """Some numeric column is sorted and not constant, so a row's position is its rank."""
    for col in zip(*rows):
        if all(isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool) for v in col):
            vals = [float(v) for v in col]
            if vals[0] != vals[-1] and vals in (sorted(vals), sorted(vals, reverse=True)):
                return True
    return False


def _mask_positions(text: str, rows: Sequence[Sequence[Any]], shown: int | None) -> str:
    """Blank out valid ranks and the statement of how many rows were shown; invalid ones stay and are checked."""
    if len(rows) > 1 and _sorted_by_number(rows):
        text = _RANK.sub(lambda m: " " if all(1 <= int(g) <= len(rows) for g in m.groups() if g) else m.group(0), text)
    if shown is not None:
        text = re.sub(rf"(?:前|列出|显示|展示)了?\s*{shown}\s*(?:行|条)", " ", text)
    return text


def check(text: str, rows: Sequence[Sequence[Any]], *, row_count: int | None = None,
          question: str | None = None, shown: int | None = None) -> NumCheck:
    """shown: how many rows the model saw, when it was told that number."""
    nums, embedded = _cell_numbers(rows)
    embedded |= question_dates(question)
    n = len(rows) if row_count is None else row_count
    ids = identifiers(text)
    cells = _text_cells(rows)
    bad_ids = [i for i in ids if i.lower() not in cells]
    rest = _mask_identifiers(text)        # numbers inside an identifier are not numbers
    rest = _mask_positions(rest, rows, shown)
    toks = tokens(rest)
    unmatched = [t.text for t in toks if not _matches(t, nums, embedded, n)]
    cn = _CN_NUM.findall(rest)
    return NumCheck(ok=not unmatched and not cn and not bad_ids, numbers=[t.text for t in toks],
                    unmatched=unmatched, chinese_numerals=cn, identifiers=ids, unmatched_identifiers=bad_ids)

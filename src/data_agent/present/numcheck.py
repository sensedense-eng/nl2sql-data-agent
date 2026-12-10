"""Number check (design D12, R12): every number in a conclusion must be found in the result set.

Allowed sources, and nothing else (not the question: a question could carry an injected number):
- every numeric cell, compared after rounding to the number of decimals written (12.35 matches 12.3456);
  a unit after the number scales it: % (also the cell x 100, for ratios), 千 x1e3, 万 x1e4, 亿 x1e8;
- the parts of a date or time value: date / datetime cells, and text cells written as a date
  (2017, 2017-01, 2017-01-31 [time]); 2017-01 gives 2017 and 1. Digits inside other text (a review, a
  name) are NOT a source: free text is data that anyone may have written, including a fake number;
- the row count.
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

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "numbers": self.numbers, "unmatched": self.unmatched,
                "chinese_numerals": self.chinese_numerals}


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


def check(text: str, rows: Sequence[Sequence[Any]], *, row_count: int | None = None) -> NumCheck:
    nums, embedded = _cell_numbers(rows)
    n = len(rows) if row_count is None else row_count
    toks = tokens(text)
    unmatched = [t.text for t in toks if not _matches(t, nums, embedded, n)]
    cn = _CN_NUM.findall(text)
    return NumCheck(ok=not unmatched and not cn, numbers=[t.text for t in toks], unmatched=unmatched,
                    chinese_numerals=cn)

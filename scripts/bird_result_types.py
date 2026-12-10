"""Numeric result types of the predictions of BIRD runs (offline: re-executes stored SQL, no LLM calls).

    python scripts/bird_result_types.py <base eval_run_id> <new eval_run_id> [--json out.json]

For each item the SQL the run actually executed (detail.executed_sql, i.e. after the guard) is executed again
as bird_ro and the Python types of the numeric values are collected:
- float   (PostgreSQL double precision / real)
- Decimal (numeric, e.g. ROUND(x::numeric, 2) or AVG of an integer column)
- int
Also counted in the SQL text: explicit casts to a float type (DOUBLE PRECISION, REAL, FLOAT, ::float...) and to
numeric (NUMERIC, DECIMAL, ::numeric).
Reports per run, and the items whose numeric type changed between the runs, with whether the item is in the
"same values, different types" category (ex_set holds, ex_official fails) in either run.
Item ids and counts only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.policy import EVAL_LIMIT, TIMEOUT_MS  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.db.executor import Executor  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402

_FLOAT_CAST = re.compile(r"\bas\s+(double\s+precision|real|float\d*)\b|::\s*(double\s+precision|real|float\d*)\b", re.I)
_NUMERIC_CAST = re.compile(r"\bas\s+(numeric|decimal)\b|::\s*(numeric|decimal)\b", re.I)


def kind(rows: list[tuple]) -> str:
    seen = set()
    for row in rows[:1000]:
        for v in row:
            if isinstance(v, bool):
                continue
            if isinstance(v, float):
                seen.add("float")
            elif isinstance(v, Decimal):
                seen.add("Decimal")
            elif isinstance(v, int):
                seen.add("int")
    if not seen:
        return "none"
    return "+".join(sorted(seen))


def load(c, rid: uuid.UUID) -> dict[str, dict]:  # type: ignore[no-untyped-def]
    return {r[0]: {"correct": bool(r[1]), "sql": r[2], "types_only": bool(r[3]) and not r[1]}
            for r in c.execute("SELECT item_id, correct, detail->>'executed_sql', (detail->>'ex_set')::boolean "
                               "FROM meta.eval_item WHERE eval_run_id = %s", (rid,)).fetchall()}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=uuid.UUID)
    ap.add_argument("new", type=uuid.UUID)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    settings = load_settings()
    with _meta(settings) as c:
        runs = {"base": load(c, args.base), "new": load(c, args.new)}
    out: dict = {"runs": {}, "changed": []}
    kinds: dict[str, dict[str, str]] = {}
    with Executor.for_bird(settings, max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS) as ex:
        for name, items in runs.items():
            k = {}
            for iid, it in items.items():
                if not it["sql"]:
                    k[iid] = "not_executed"
                    continue
                r = ex.run(it["sql"], max_rows=EVAL_LIMIT, timeout_ms=TIMEOUT_MS)
                k[iid] = kind(r.rows) if r.ok else "error"
            kinds[name] = k
            out["runs"][name] = {
                "numeric_kind": dict(Counter(k.values())),
                "sql_with_float_cast": sum(1 for it in items.values() if it["sql"] and _FLOAT_CAST.search(it["sql"])),
                "sql_with_numeric_cast": sum(1 for it in items.values() if it["sql"] and _NUMERIC_CAST.search(it["sql"])),
                "types_only_items": sorted((i for i, it in items.items() if it["types_only"]), key=int),
            }
    for iid in sorted(set(kinds["base"]) & set(kinds["new"]), key=int):
        a, b = kinds["base"][iid], kinds["new"][iid]
        if a != b:
            out["changed"].append({"item_id": iid, "base": a, "new": b,
                                   "base_correct": runs["base"][iid]["correct"],
                                   "new_correct": runs["new"][iid]["correct"],
                                   "types_only_base": runs["base"][iid]["types_only"],
                                   "types_only_new": runs["new"][iid]["types_only"]})
    if args.json:
        args.json.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

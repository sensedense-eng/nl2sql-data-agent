"""Offline recall of the column value hints on BIRD (no LLM): does the hint block show the text values the
gold SQL uses? (stage3_plan T3, Q3-3)

    python scripts/value_hints_recall.py [--subset smoke|full|ids:1,2] [--show 40,144] [--json out.json]

Definitions (per item; gold SQL parsed with sqlglot, dialect postgres):
- gold literal: a string literal used as a filter value in the gold SQL: its nearest enclosing predicate is a
  comparison (= <> < > ...), IN, LIKE / ILIKE or POSITION(... IN ...), with no COALESCE / SUBSTRING / CAST
  in between (those are the gold's type-conversion scaffolding, not filter values; Q3-3). LIKE wildcards
  are stripped; empty literals, literals without a letter or digit, and ISO dates are dropped.
- indexable: the literal's word sequence equals (exact) or occurs inside (contains) some value of an
  indexed column of the item's database. Literals that are not indexable cannot be hinted by design.
- value hit: the hint block shows a value whose word sequence equals or contains the literal's.
- column hit: the hint block shows a column in which the literal is exact or contained.
Also: how many items get a block at all, block size (characters; tokens ~ characters / 4), columns shown.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import re
import statistics
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
from data_agent.bird import catalog  # noqa: E402
from data_agent.bird import value_index as bv  # noqa: E402
from data_agent.bird.data import load_items, tables_by_db  # noqa: E402
from data_agent.bird.lock import load_lock  # noqa: E402
from data_agent.bird.subset import read_ids  # noqa: E402
from data_agent.values.index import PARAMS, keys  # noqa: E402

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_ALNUM = re.compile(r"[^\W_]")


def gold_literals(sql: str) -> list[str]:
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return []
    out = []
    for lit in tree.find_all(exp.Literal):
        if not lit.is_string or not _is_filter_value(lit):
            continue
        v = lit.this.strip("%").replace("%", " ").replace("_", " ") if isinstance(lit.parent, (exp.Like, exp.ILike)) \
            else lit.this
        if v.strip() and _ALNUM.search(v) and not _DATE.match(v.strip()) and v not in out:
            out.append(v)
    return out


_PREDICATES = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Like, exp.ILike, exp.StrPosition)
_SCAFFOLD = (exp.Coalesce, exp.Substring, exp.Cast, exp.TryCast, exp.RegexpLike, exp.Select)


def _is_filter_value(lit: exp.Expression) -> bool:
    node = lit.parent
    while node is not None:
        if isinstance(node, _SCAFFOLD):
            return False
        if isinstance(node, _PREDICATES):
            return True
        node = node.parent
    return False


def _within(k: tuple[str, ...], vk: tuple[str, ...]) -> bool:
    n = len(k)
    return any(vk[i:i + n] == k for i in range(len(vk) - n + 1))


_COLS_CACHE: dict[tuple[str, tuple[str, ...]], list[tuple[str, str]]] = {}


def _literal_columns(db: str, vh, k: tuple[str, ...]) -> list[tuple[str, str]]:  # type: ignore[no-untyped-def]
    if (db, k) not in _COLS_CACHE:
        _COLS_CACHE[(db, k)] = [(c.table, c.column) for c in vh.index.columns
                                if any(_within(k, keys(v)) for v in c.values)]
    return _COLS_CACHE[(db, k)]


def evaluate(items, hints, params, show=frozenset()):  # type: ignore[no-untyped-def]
    """(summary, rows) for one parameter set. hints: db_id -> ValueHints (params are swapped in)."""
    rows = []
    for it in items:
        vh = replace(hints[it.db_id], params=params)
        h = vh.hint(it.question, it.evidence)
        shown = [c for c in h.columns if c["shown"]]
        shown_keys = {(c["table"], c["column"]): [keys(v["value"]) for v in c["values"]] for c in shown}
        lits = []
        for lit in gold_literals(it.gold_sql):
            k = keys(lit)
            if not k:
                continue
            cols = _literal_columns(it.db_id, vh, k)
            value_hit = any(_within(k, vk) for vks in shown_keys.values() for vk in vks)
            column_hit = any(col in shown_keys for col in cols)
            lits.append({"literal": lit, "indexable": bool(cols), "columns": [".".join(c) for c in cols[:5]],
                         "value_hit": value_hit, "column_hit": column_hit})
        rows.append({"item_id": it.question_id, "db_id": it.db_id, "chars": h.chars, "columns_shown": len(shown),
                     "columns_matched": len(h.columns), "literals": lits, "dropped": h.dropped})
        if it.question_id in show:
            print(f"===== item {it.question_id} ({it.db_id})\nQ: {it.question}\nE: {it.evidence}\n"
                  f"{h.block or '(no block)'}\ndropped: {h.dropped}\nliterals: {lits}\n")
    idx = [lit for r in rows for lit in r["literals"] if lit["indexable"]]
    items_idx = [r for r in rows if any(lit["indexable"] for lit in r["literals"])]
    chars = [r["chars"] for r in rows]
    nonempty = [c for c in chars if c]
    summary = {
        "items": len(rows),
        "items_with_block": len(nonempty),
        "block_chars": {"mean_all": round(statistics.mean(chars), 1), "mean_nonempty": round(statistics.mean(nonempty), 1)
                        if nonempty else 0, "max": max(chars)},
        "columns_shown_mean": round(statistics.mean(r["columns_shown"] for r in rows), 2),
        "gold_literals": sum(len(r["literals"]) for r in rows),
        "indexable_literals": len(idx),
        "value_hit": sum(lit["value_hit"] for lit in idx),
        "column_hit": sum(lit["column_hit"] for lit in idx),
        "items_with_indexable_literal": len(items_idx),
        "items_all_values_hit": sum(all(lit["value_hit"] for lit in r["literals"] if lit["indexable"]) for r in items_idx),
        "items_any_value_hit": sum(any(lit["value_hit"] for lit in r["literals"] if lit["indexable"]) for r in items_idx),
        "missed": [(r["item_id"], lit["literal"], lit["columns"][:2]) for r in rows for lit in r["literals"]
                   if lit["indexable"] and not lit["value_hit"]],
    }
    return summary, rows


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", default="smoke")
    ap.add_argument("--show", default="", help="item ids whose hint block is printed")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=JSON", help="override a PARAMS entry")
    ap.add_argument("--grid", action="store_true",
                    help="discrimination filter grid: max_candidate_columns x max_value_share, one line each")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    lock = load_lock()
    items, _ = load_items(lock)
    if args.subset == "smoke":
        ids = set(read_ids())
        items = [it for it in items if it.question_id in ids]
    elif args.subset.startswith("ids:"):
        ids = {int(x) for x in args.subset[4:].split(",")}
        items = [it for it in items if it.question_id in ids]
    show = frozenset(int(x) for x in args.show.split(",") if x.strip())
    tables = tables_by_db(lock)
    hints = {db: bv.load_hints(db, catalog.load(db, tables[db]), lock) for db in sorted({it.db_id for it in items})}
    params = dict(PARAMS)
    for kv in args.set:
        k, v = kv.split("=", 1)
        if k not in PARAMS:
            raise SystemExit(f"unknown parameter {k}")
        params[k] = json.loads(v)
    if args.grid:
        print("max_cols max_share | value_hit col_hit items_all items_with_block mean_all mean_nonempty max cols_shown")
        for k in (None, 2, 3, 4, 5):
            for r in (None, 0.5, 0.3, 0.2, 0.1, 0.05):
                s, _ = evaluate(items, hints, {**params, "max_candidate_columns": k, "max_value_share": r})
                print(f"{str(k):>8} {str(r):>9} | {s['value_hit']:>9} {s['column_hit']:>7} {s['items_all_values_hit']:>9} "
                      f"{s['items_with_block']:>16} {s['block_chars']['mean_all']:>8} {s['block_chars']['mean_nonempty']:>13} "
                      f"{s['block_chars']['max']:>4} {s['columns_shown_mean']:>10}", flush=True)
        return 0
    summary, rows = evaluate(items, hints, params, show)
    summary["params"] = {k: params[k] for k in ("min_coverage", "max_candidate_columns", "max_value_share", "fuzzy")}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if args.json:
        args.json.write_text(json.dumps({"summary": summary, "items": rows}, ensure_ascii=False, indent=1),
                             encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

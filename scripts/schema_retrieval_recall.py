"""Offline check of schema retrieval on BIRD (T7, no LLM): do the kept tables cover the tables the gold SQL
uses, and how much shorter is the schema text?

    python scripts/schema_retrieval_recall.py [--subset smoke|full] [--grid] [--json out.json]

Per item: gold tables = every table name in the gold SQL (sqlglot, postgres; CTE names excluded), matched
case-insensitively to the database's tables. Covered = every gold table kept. Schema size = characters of
the rendered CREATE TABLE text (tokens ~ characters / 4), full vs retrieved.
--grid: the parameter grid (k x min_ratio x bridge x parents) on the chosen subset, for choosing PARAMS on smoke
only (D19). Prints item ids and numbers only (S2-5).
"""
from __future__ import annotations

import argparse
import itertools
import json
import statistics
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird import catalog  # noqa: E402
from data_agent.bird.data import load_items, tables_by_db  # noqa: E402
from data_agent.bird.lock import load_lock  # noqa: E402
from data_agent.bird.subset import read_ids  # noqa: E402
from data_agent.schema.retriever import PARAMS, SchemaRetriever  # noqa: E402


def gold_tables(sql: str, known: set[str]) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    out = set()
    for t in tree.find_all(exp.Table):
        n = t.name.lower()
        if n in known and n not in ctes:
            out.add(n)
    return out


def evaluate(items, catalogs, params) -> dict:  # type: ignore[no-untyped-def]
    rets = {db: SchemaRetriever(c, params) for db, c in catalogs.items()}
    full_len = {db: len(c.render()) for db, c in catalogs.items()}
    rows = []
    for it in items:
        r = rets[it.db_id]
        known = {n.lower(): n for n in r.catalog.tables}
        gold = {known[g] for g in gold_tables(it.gold_sql, set(known))}
        text, sel = r.schema_text(it.question, it.evidence)
        rows.append({"id": it.question_id, "db": it.db_id, "gold": sorted(gold), "kept": sel.tables,
                     "covered": gold <= set(sel.tables), "missing": sorted(gold - set(sel.tables)),
                     "full": sel.full, "chars": len(text), "full_chars": full_len[it.db_id]})
    n = len(rows)
    chars, full = sum(x["chars"] for x in rows), sum(x["full_chars"] for x in rows)
    return {"params": params, "n": n, "covered": sum(x["covered"] for x in rows),
            "not_covered": [x["id"] for x in rows if not x["covered"]],
            "retrieved_items": sum(not x["full"] for x in rows),
            "chars_full": full, "chars_retrieved": chars, "saving": round(1 - chars / full, 4),
            "mean_tables_kept": round(statistics.mean(len(x["kept"]) for x in rows), 2),
            "items": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subset", default="smoke", choices=["smoke", "full"])
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    lock = load_lock()
    items, _ = load_items(lock)
    if args.subset == "smoke":
        ids = set(read_ids())
        items = [it for it in items if it.question_id in ids]
    tables = tables_by_db(lock)
    catalogs = {db: catalog.load(db, tables[db]) for db in sorted({it.db_id for it in items})}
    if args.grid:
        out = []
        for k, ratio, bridge, parents in itertools.product((1, 2, 3, 4, 5), (0.0, 0.2, 0.4), (True, False),
                                                           (True, False)):
            m = evaluate(items, catalogs, {**PARAMS, "k": k, "min_ratio": ratio, "bridge": bridge,
                                           "parents": parents})
            out.append({x: m[x] for x in ("params", "covered", "saving", "mean_tables_kept", "not_covered")})
            print(f"k={k} ratio={ratio} bridge={bridge} parents={parents}: covered {m['covered']}/{m['n']} "
                  f"saving {m['saving']:.1%} "
                  f"tables {m['mean_tables_kept']} missing {m['not_covered']}")
        result: dict = {"grid": out}
    else:
        result = evaluate(items, catalogs, PARAMS)
        print(json.dumps({k: v for k, v in result.items() if k != "items"}, ensure_ascii=False, indent=1))
        for x in result["items"]:
            if not x["covered"]:
                print(f"  not covered {x['id']} {x['db']}: missing {x['missing']} kept {x['kept']}")
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

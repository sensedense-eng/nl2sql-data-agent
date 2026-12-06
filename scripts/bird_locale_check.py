"""How much does the bird database's C locale change gold results? (stage2_plan, locale note)

The bird database uses LC_COLLATE / LC_CTYPE = C, like olist and agent_meta. Under C, lower()/upper()/
initcap(), ILIKE and ~* fold ASCII letters only, and text sorts by byte value. The official environment's
locale is not stated (PostgreSQL docker images default to en_US.utf8), so this measures, for every gold SQL:

1. case folding: items using LOWER / UPPER / INITCAP / ILIKE / ~* (and !~*); of those, items where a
   column inside such a call holds non-ASCII text in its database (the plan's definition);
2. empirically: the gold re-run with those arguments given COLLATE "und-x-icu" (Unicode case folding),
   compared with the plain gold result (raw multiset and the official set rule);
3. text ordering: ORDER BY keys that accept a collation re-run with COLLATE "und-x-icu" (ICU root order,
   close to en_US), compared the same way. Only ORDER BY is rewritten: text <, >, MIN/MAX are not.
A control run (sqlglot round trip, no COLLATE) must equal the original, otherwise the item is reported
as "roundtrip_differs" and not counted.

Read-only, as bird_ro. Prints a JSON report.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird.data import load_items, tables_by_db  # noqa: E402
from data_agent.bird.ex import ex_official  # noqa: E402
from data_agent.bird.policy import GOLD_MAX_ROWS, TIMEOUT_MS  # noqa: E402
from data_agent.bird.run_ex import identical  # noqa: E402
from data_agent.config import load_settings  # noqa: E402
from data_agent.db.executor import Executor  # noqa: E402

ICU = "und-x-icu"
CASE_NODES = (exp.Lower, exp.Upper, exp.Initcap, exp.ILike, exp.RegexpILike)


def collate(e: exp.Expression) -> exp.Expression:
    return exp.Collate(this=e.copy(), expression=exp.Identifier(this=ICU, quoted=True))


def case_calls(tree: exp.Expression) -> list[exp.Expression]:
    return [n for n in tree.find_all(*CASE_NODES)]


def fold_args(node: exp.Expression) -> list[exp.Expression]:
    """The expressions whose collation decides the folding."""
    if isinstance(node, (exp.ILike, exp.RegexpILike)):
        return [node.this]
    return [node.this]


def rewrite_case(sql: str) -> str | None:
    tree = sqlglot.parse_one(sql, read="postgres")
    calls = case_calls(tree)
    if not calls:
        return None
    for n in calls:
        arg = fold_args(n)[0]
        arg.replace(collate(arg))
    return tree.sql(dialect="postgres")


def ordered_keys(tree: exp.Expression) -> list[exp.Ordered]:
    return list(tree.find_all(exp.Ordered))


def rewrite_order(sql: str, keep: set[int]) -> str:
    tree = sqlglot.parse_one(sql, read="postgres")
    for i, o in enumerate(ordered_keys(tree)):
        if i in keep:
            o.this.replace(collate(o.this))
    return tree.sql(dialect="postgres")


def non_ascii_columns(ex: Executor, db_tables: tuple[str, ...], names: set[str]) -> list[str]:
    hits = []
    for name in sorted(names):
        r = ex.run("SELECT table_name FROM information_schema.columns WHERE table_schema = 'bird' "
                   f"AND lower(column_name) = lower($${name}$$) AND data_type = 'text'", timeout_ms=TIMEOUT_MS)
        for (t,) in r.rows:
            if t not in db_tables:
                continue
            col = '"' + next(c for c in _columns(ex, t) if c.lower() == name.lower()).replace('"', '""') + '"'
            q = f"SELECT EXISTS (SELECT 1 FROM bird.\"{t}\" WHERE {col} ~ '[^\\x01-\\x7f]')"
            if ex.run(q, timeout_ms=TIMEOUT_MS).rows == [(True,)]:
                hits.append(f"{t}.{name}")
    return hits


_COLS: dict[str, list[str]] = {}


def _columns(ex: Executor, table: str) -> list[str]:
    if table not in _COLS:
        _COLS[table] = [c for (c,) in ex.run(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'bird' "
            f"AND table_name = $${table}$$", timeout_ms=TIMEOUT_MS).rows]
    return _COLS[table]


def compare(base, other) -> dict:  # type: ignore[no-untyped-def]
    if not other.ok:
        return {"ok": False, "error": f"{other.sqlstate}: {other.error_message}"}
    return {"ok": True, "identical": identical(base.rows, other.rows), "ex_official": ex_official(base.rows, other.rows)}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    items, sha = load_items()
    tables = tables_by_db()
    s = load_settings()
    out: dict = {"questions_sha256": sha, "collation_compared": ICU, "case": defaultdict(list),
                 "order": defaultdict(list), "parse_errors": []}
    with Executor.for_bird(s, max_rows=GOLD_MAX_ROWS, timeout_ms=TIMEOUT_MS) as ex:
        for it in items:
            try:
                tree = sqlglot.parse_one(it.gold_sql, read="postgres")
            except sqlglot.errors.ParseError as e:
                out["parse_errors"].append({"item_id": it.item_id, "error": str(e)[:200]})
                continue
            base = ex.run(it.gold_sql)
            control = ex.run(tree.sql(dialect="postgres"))
            if not (base.ok and control.ok and identical(base.rows, control.rows)):
                out["case" if case_calls(tree) else "order"]["roundtrip_differs"].append(it.item_id)
                continue
            calls = case_calls(tree)
            if calls:
                out["case"]["uses_case_folding"].append(it.item_id)
                names = {c.name for n in calls for a in fold_args(n) for c in a.find_all(exp.Column)}
                hits = non_ascii_columns(ex, tables[it.db_id], names)
                if hits:
                    out["case"]["non_ascii_columns"].append({"item_id": it.item_id, "columns": hits})
                cmp = compare(base, ex.run(rewrite_case(it.gold_sql) or ""))
                if not cmp["ok"]:
                    out["case"]["rewrite_error"].append({"item_id": it.item_id, "error": cmp["error"]})
                elif not cmp["identical"]:
                    out["case"]["result_differs"].append({"item_id": it.item_id, "ex_official_same": cmp["ex_official"]})
            keys = ordered_keys(tree)
            if keys:
                keep = {i for i in range(len(keys)) if ex.run(rewrite_order(it.gold_sql, {i})).ok}
                if keep:
                    out["order"]["text_order_keys"].append(it.item_id)
                    cmp = compare(base, ex.run(rewrite_order(it.gold_sql, keep)))
                    if not cmp["ok"]:
                        out["order"]["rewrite_error"].append({"item_id": it.item_id, "error": cmp["error"]})
                    elif not cmp["identical"]:
                        out["order"]["result_differs"].append({"item_id": it.item_id,
                                                               "ex_official_same": cmp["ex_official"]})
    for k in ("case", "order"):
        out[k] = dict(out[k])
    summary = {
        "uses_case_folding": len(out["case"].get("uses_case_folding", [])),
        "case_folding_on_non_ascii_columns": len(out["case"].get("non_ascii_columns", [])),
        "case_result_differs_under_icu": len(out["case"].get("result_differs", [])),
        "text_order_by": len(out["order"].get("text_order_keys", [])),
        "order_result_differs_under_icu": len(out["order"].get("result_differs", [])),
        "order_differs_and_official_ex_changes": sum(not d["ex_official_same"]
                                                     for d in out["order"].get("result_differs", [])),
        "case_differs_and_official_ex_changes": sum(not d["ex_official_same"]
                                                    for d in out["case"].get("result_differs", [])),
        "roundtrip_differs": len(out["case"].get("roundtrip_differs", [])) + len(out["order"].get("roundtrip_differs", [])),
        "parse_errors": len(out["parse_errors"]),
    }
    print(json.dumps({"summary": summary, **out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

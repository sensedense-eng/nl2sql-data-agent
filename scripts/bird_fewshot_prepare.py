"""Few-shot example pool from BIRD train (task T5, design D8; offline, no LLM calls, no train databases).

    python scripts/bird_fewshot_prepare.py [--train data/bird/train/train-00000-of-00001.jsonl] [--json stats.json]

Steps, each reported with the number of items left:
1. load      the filtered BIRD train questions (Hugging Face birdsql/bird23-train-filtered @ 4068469, 6,601 items);
             exact duplicates (same db_id, question, SQL) are dropped
2. leak      no train database may be a mini-dev database; no train question or SQL may equal (after
             normalising case and whitespace) a mini-dev one; near-duplicate questions (word Jaccard >= 0.8)
             are listed and dropped as well. Mini-dev items are only read for this check.
3. transpile SQLite -> PostgreSQL with sqlglot (unsupported features raise); the output must parse as PostgreSQL
4. dialect   constructs whose meaning may differ between SQLite and PostgreSQL are flagged on the SQLite source;
             each flag has a handling: exclude (default) or keep (only where sqlglot's rewrite keeps the meaning)
5. guard     the PostgreSQL SQL must pass the guard with the BIRD policy's settings. Train tables are unknown
             (no train databases), so the allowed tables are the ones the SQL itself references; every other
             guard rule applies unchanged.
Writes the pool to data/bird/train/fewshot_pool.jsonl (git-ignored, BIRD-derived) and prints counts only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from data_agent.bird.data import load_items  # noqa: E402
from data_agent.bird.policy import BIRD_SCHEMA, EVAL_LIMIT, MAX_JOINS  # noqa: E402
from data_agent.sql.guard import GuardPolicy, _ident_name, check  # noqa: E402

TRAIN = ROOT / "data" / "bird" / "train" / "train-00000-of-00001.jsonl"
POOL = ROOT / "data" / "bird" / "train" / "fewshot_pool.jsonl"

# flag -> handling. "keep" only where sqlglot's rewrite keeps SQLite's meaning (see the plan for each).
HANDLING = {
    "like": "exclude",              # SQLite LIKE ignores ASCII case, PostgreSQL LIKE does not
    "int_division": "exclude",      # a / b with no float operand: truncates on integers; column types differ
    "group_by_nonagg": "exclude",   # SQLite allows bare columns not in GROUP BY; PostgreSQL rejects them
    "datetime": "exclude",          # strftime / julianday / date / datetime / time / 'now': formats and types differ
    "concat": "exclude",            # || : NULL propagates in both, but operand types and affinity differ
    "substr_negative": "exclude",   # SUBSTR(x, -n) counts from the end in SQLite only
    "cast_real": "keep",            # CAST(x AS REAL) -> DOUBLE PRECISION: SQLite REAL is an 8-byte float too
    "iif": "keep",                  # IIF(c, a, b) -> CASE WHEN c THEN a ELSE b END: same meaning
}
_DATETIME = re.compile(r"\b(strftime|julianday|datetime|date|time|unixepoch)\s*\(|'now'", re.I)
_IIF = re.compile(r"\biif\s*\(", re.I)
_FLOAT_TYPES = {"REAL", "FLOAT", "DOUBLE", "DECIMAL", "NUMERIC", "DOUBLE PRECISION"}


def norm(s: str) -> str:
    return " ".join(s.casefold().split())


def words(s: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", s.casefold()))


def _has_float(node: exp.Expression) -> bool:
    for n in node.walk():
        if isinstance(n, exp.Cast) and n.to.sql(dialect="sqlite").upper() in _FLOAT_TYPES:
            return True
        if isinstance(n, exp.Literal) and not n.is_string and "." in n.this:
            return True
    return False


def _group_by_nonagg(tree: exp.Expression) -> bool:
    for sel in tree.find_all(exp.Select):
        group = sel.args.get("group")
        if not group:
            continue
        keys = {g.sql(dialect="sqlite").lower() for g in group.expressions}
        aliases = {}
        for e in sel.expressions:
            if isinstance(e, exp.Alias):
                aliases[e.alias.lower()] = e
        for e in sel.expressions:
            inner = e.this if isinstance(e, exp.Alias) else e
            if inner.sql(dialect="sqlite").lower() in keys or (isinstance(e, exp.Alias) and e.alias.lower() in keys):
                continue
            for col in inner.find_all(exp.Column):
                if col.find_ancestor(exp.AggFunc, exp.Window) is not None:
                    continue
                if col.find_ancestor(exp.Subquery) not in (None,) and col.find_ancestor(exp.Select) is not sel:
                    continue
                if col.sql(dialect="sqlite").lower() not in keys and col.name.lower() not in keys:
                    return True
    return False


def dialect_flags(sql: str, tree: exp.Expression) -> list[str]:
    f = []
    if any(True for _ in tree.find_all(exp.Like)):
        f.append("like")
    if any(not (_has_float(d.this) or _has_float(d.expression)) for d in tree.find_all(exp.Div)):
        f.append("int_division")
    if _group_by_nonagg(tree):
        f.append("group_by_nonagg")
    if _DATETIME.search(sql):
        f.append("datetime")
    if any(True for _ in tree.find_all(exp.DPipe)):
        f.append("concat")
    for s in tree.find_all(exp.Substring):
        start = s.args.get("start")
        if isinstance(start, exp.Neg) or (isinstance(start, exp.Literal) and start.this.startswith("-")):
            f.append("substr_negative")
            break
    if any(isinstance(c, exp.Cast) and c.to.sql(dialect="sqlite").upper() == "REAL" for c in tree.find_all(exp.Cast)):
        f.append("cast_real")
    if _IIF.search(sql):
        f.append("iif")
    return f


def referenced_tables(tree: exp.Expression) -> frozenset[str]:
    """Table names as the guard reads them (quoted names keep their case, unquoted ones fold to lower)."""
    ctes = {c.alias.lower() for c in tree.find_all(exp.CTE)}
    return frozenset(_ident_name(t.this) for t in tree.find_all(exp.Table)
                     if isinstance(t.this, exp.Identifier) and t.name.lower() not in ctes)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=Path, default=TRAIN)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    raw = [json.loads(line) for line in args.train.read_text(encoding="utf-8").splitlines() if line.strip()]
    steps: dict[str, int] = {"raw": len(raw)}

    seen, items = set(), []
    for r in raw:
        k = (r["db_id"], norm(r["question"]), norm(r["SQL"]))
        if k not in seen:
            seen.add(k)
            items.append(r)
    steps["after_dedup"] = len(items)

    dev, _ = load_items()
    dev_dbs = {it.db_id for it in dev}
    dev_q = {norm(it.question) for it in dev}
    dev_sql = {norm(it.gold_sql) for it in dev}
    dev_words = [words(it.question) for it in dev]
    leak = {"train_dbs": len({r["db_id"] for r in items}), "shared_dbs": sorted({r["db_id"] for r in items} & dev_dbs),
            "same_question": 0, "same_sql": 0, "near_duplicate_question": 0,
            "question_jaccard_0_6_to_0_8_kept": 0}
    kept = []
    for r in items:
        if r["db_id"] in dev_dbs:
            continue
        if norm(r["question"]) in dev_q:
            leak["same_question"] += 1
            continue
        if norm(r["SQL"]) in dev_sql:
            leak["same_sql"] += 1
            continue
        w = words(r["question"])
        best = max(len(w & d) / max(1, len(w | d)) for d in dev_words)
        if best >= 0.8:
            leak["near_duplicate_question"] += 1
            continue
        if best >= 0.6:
            leak["question_jaccard_0_6_to_0_8_kept"] += 1
        kept.append(r)
    steps["after_leak_check"] = len(kept)

    fails: Counter[str] = Counter()
    transpiled = []
    for r in kept:
        try:
            tree = sqlglot.parse_one(r["SQL"], read="sqlite")
            pg = sqlglot.transpile(r["SQL"], read="sqlite", write="postgres", unsupported_level=ErrorLevel.RAISE)[0]
            sqlglot.parse_one(pg, read="postgres")
        except Exception as e:  # noqa: BLE001 - any failure means "not transpiled"
            fails[type(e).__name__] += 1
            continue
        transpiled.append({**r, "sql_pg": pg, "flags": dialect_flags(r["SQL"], tree)})
    steps["transpiled"] = len(transpiled)

    flag_counts = Counter(f for r in transpiled for f in r["flags"])
    excluded_only = Counter()
    dialect_ok = []
    for r in transpiled:
        bad = [f for f in r["flags"] if HANDLING[f] == "exclude"]
        if len(bad) == 1:
            excluded_only[bad[0]] += 1
        if not bad:
            dialect_ok.append(r)
    steps["after_dialect_filter"] = len(dialect_ok)

    rules: Counter[str] = Counter()
    pool = []
    for r in dialect_ok:
        tree = sqlglot.parse_one(r["sql_pg"], read="postgres")
        policy = GuardPolicy(allowed_schema=BIRD_SCHEMA, allowed_tables=referenced_tables(tree),
                             default_limit=EVAL_LIMIT, max_limit=EVAL_LIMIT, max_joins=MAX_JOINS)
        g = check(r["sql_pg"], policy)
        if not g.ok:
            rules[f"{g.rule_id} {g.message.split('(')[0].split(':')[0][:60]}"] += 1
            continue
        pool.append({"db_id": r["db_id"], "question": r["question"], "evidence": r["evidence"],
                     "sql": r["sql_pg"], "flags": r["flags"]})
    steps["after_guard"] = len(pool)

    POOL.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pool), encoding="utf-8")
    out = {
        "steps": steps,
        "transpile_failure_rate": round(1 - steps["transpiled"] / steps["after_leak_check"], 4),
        "transpile_failures": dict(fails),
        "leak": leak,
        "dialect_flags_on_transpiled": {f: {"items": flag_counts.get(f, 0), "handling": h,
                                            "only_reason_for_exclusion": excluded_only.get(f, 0)}
                                        for f, h in HANDLING.items()},
        "guard_rejections": dict(rules.most_common()),
        "pool_dbs": len({p["db_id"] for p in pool}),
        "pool_kept_flags": dict(Counter(f for p in pool for f in p["flags"])),
        "pool_file": str(POOL.relative_to(ROOT)),
    }
    if args.json:
        args.json.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""How the A+V value hints were used in a run, item by item (offline, no LLM calls).

    python scripts/bird_hints_usage.py <base A eval_run_id> <A+V eval_run_id> [--json out.json] [--show]

For each item of the A+V run, from the `value_hints` trace step and the stored SQL:
- block:       a hint block was shown (columns with shown = true)
- gold_hit:    a gold filter literal (same definition as scripts/value_hints_recall.py) is inside a shown value
- pred_uses:   a string literal of the A+V pred SQL matches a shown value (same words, or inside one)
- pred_gold:   the A+V pred uses each hit gold literal (word-key match) somewhere in its string literals

Groups reported:
- hinted_not_used: the gold value was in the block, the A+V answer is wrong, and the pred does not use it
- gold_hit_but_wrong: the gold value was in the block, yet the A+V answer is wrong (for whatever reason)
- interference:    A right, A+V wrong, and a block was shown
- helped:          A wrong, A+V right, and a block was shown
For the last two, hint_uses_not_in_base lists hinted columns whose values the A+V pred uses and the A pred
does not: a pointer to whether the hint changed the SQL. Whether it caused the flip needs reading the SQL.
Only item ids, table.column names and counts are printed unless --show (values stay out of committed docs).
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from data_agent.config import load_settings  # noqa: E402
from data_agent.evaluation.security import _meta  # noqa: E402
from data_agent.values.index import keys  # noqa: E402
from value_hints_recall import gold_literals  # noqa: E402


def _within(k: tuple[str, ...], vk: tuple[str, ...]) -> bool:
    n = len(k)
    return n > 0 and any(vk[i:i + n] == k for i in range(len(vk) - n + 1))


def pred_literals(sql: str | None) -> list[tuple[str, ...]]:
    if not sql:
        return []
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError):
        return []
    out = []
    for lit in tree.find_all(exp.Literal):
        if lit.is_string:
            k = keys(lit.this.replace("%", " ").replace("_", " ") if isinstance(lit.parent, (exp.Like, exp.ILike))
                     else lit.this)
            if k:
                out.append(k)
    return out


def load(c, rid: uuid.UUID) -> dict[str, dict]:  # type: ignore[no-untyped-def]
    rows = c.execute(
        """SELECT i.item_id, i.db_id, i.correct, i.gold_sql, i.pred_sql,
                  (SELECT s.output FROM meta.trace_step s WHERE s.run_id = i.run_id AND s.step_type = 'value_hints'
                    ORDER BY s.seq LIMIT 1)
             FROM meta.eval_item i WHERE i.eval_run_id = %s""", (rid,)).fetchall()
    return {r[0]: {"db_id": r[1], "correct": bool(r[2]), "gold_sql": r[3], "pred_sql": r[4], "hints": r[5]}
            for r in rows}


def analyse(base: dict[str, dict], new: dict[str, dict]) -> dict:  # type: ignore[type-arg]
    per_item = []
    for iid in sorted(new, key=int):
        n, b = new[iid], base.get(iid)
        h = n["hints"] or {}
        shown = [col for col in h.get("columns", []) if col.get("shown")]
        shown_vals = [(f"{col['table']}.{col['column']}", v["value"], keys(v["value"]))
                      for col in shown for v in col.get("values", [])]
        golds = [(g, keys(g)) for g in gold_literals(n["gold_sql"])]
        gold_hits = [(g, gk) for g, gk in golds if any(_within(gk, vk) for _, _, vk in shown_vals)]
        plits = pred_literals(n["pred_sql"])
        used = [(col, v) for col, v, vk in shown_vals if any(pk == vk or _within(pk, vk) for pk in plits)]
        used_non_gold = [(col, v) for col, v in used
                         if not any(_within(gk, keys(v)) or gk == keys(v) for _, gk in golds)]
        missing_gold = [g for g, gk in gold_hits if not any(pk == gk or _within(gk, pk) for pk in plits)]
        blits = pred_literals(b["pred_sql"]) if b else []
        new_vs_base = [(col, v) for col, v, vk in shown_vals
                       if any(pk == vk or _within(pk, vk) for pk in plits)
                       and not any(pk == vk or _within(pk, vk) for pk in blits)]
        per_item.append({
            "item_id": iid, "db_id": n["db_id"], "base_correct": b["correct"] if b else None,
            "new_correct": n["correct"], "block": bool(shown), "chars": h.get("chars", 0),
            "columns_shown": sorted({col for col, _, _ in shown_vals}),
            "gold_literals": len(golds), "gold_hit": len(gold_hits),
            "pred_uses_hint": len(used), "pred_uses_non_gold_hint": sorted({col for col, _ in used_non_gold}),
            "hit_gold_not_in_pred": len(missing_gold),
            "hint_uses_not_in_base": sorted({col for col, _ in new_vs_base}),
            "_show": {"used": used, "used_non_gold": used_non_gold, "missing_gold": missing_gold,
                      "new_vs_base": new_vs_base},
        })
    blocks = [r for r in per_item if r["block"]]
    hinted_not_used = [r for r in per_item if r["gold_hit"] and not r["new_correct"] and r["hit_gold_not_in_pred"]]
    interference = [r for r in per_item if r["base_correct"] and not r["new_correct"] and r["block"]]
    helped = [r for r in per_item if r["base_correct"] is False and r["new_correct"] and r["block"]]
    return {
        "items": len(per_item),
        "items_with_block": len(blocks),
        "items_block_with_gold_value": sum(1 for r in blocks if r["gold_hit"]),
        "items_pred_uses_hinted_value": sum(1 for r in blocks if r["pred_uses_hint"]),
        "items_with_gold_literal": sum(1 for r in per_item if r["gold_literals"]),
        "hinted_not_used": [r["item_id"] for r in hinted_not_used],
        "gold_hit_but_wrong": [r["item_id"] for r in per_item if r["gold_hit"] and not r["new_correct"]],
        "interference": [{"item_id": r["item_id"], "gold_hit": r["gold_hit"],
                          "hint_uses_not_in_base": r["hint_uses_not_in_base"]} for r in interference],
        "helped": [{"item_id": r["item_id"], "gold_hit": r["gold_hit"],
                    "hint_uses_not_in_base": r["hint_uses_not_in_base"]} for r in helped],
        "per_item": per_item,
    }


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=uuid.UUID)
    ap.add_argument("new", type=uuid.UUID)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--show", action="store_true", help="also print the hinted values involved (not for docs)")
    args = ap.parse_args()
    with _meta(load_settings()) as c:
        base, new = load(c, args.base), load(c, args.new)
    r = analyse(base, new)
    show = {r_["item_id"]: r_.pop("_show") for r_ in r["per_item"]}
    if args.json:
        args.json.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in r.items() if k != "per_item"}, ensure_ascii=False, indent=1))
    if args.show:
        for iid in r["hinted_not_used"] + [x["item_id"] for x in r["interference"] + r["helped"]]:
            print(iid, json.dumps(show[iid], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

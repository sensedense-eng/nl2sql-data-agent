"""Execute gold_sql (and naive_sql for trap items) of the golden draft and summarise results.

Helps the reviewer check each item before signing. Uses the item's role account.

    .venv\\Scripts\\python.exe eval\\check_golden_draft.py [--show N]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg
import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
ENV = dotenv_values(ROOT / ".env")
KEYS = {"agent_hq": "AGENT_HQ_PASSWORD", "agent_sp": "AGENT_SP_PASSWORD", "agent_rj": "AGENT_RJ_PASSWORD"}


def run(role: str, sql: str):
    with psycopg.connect(host=ENV.get("PG_HOST") or "localhost", port=int(ENV.get("PG_PORT") or 5432),
                         user=role, password=ENV[KEYS[role]], dbname="olist") as conn:
        cur = conn.execute(sql)
        return [d.name for d in cur.description], cur.fetchall()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(ROOT / "eval" / "olist_golden_draft.yaml"))
    ap.add_argument("--show", type=int, default=5, help="rows to print per query")
    args = ap.parse_args()
    items = yaml.safe_load(Path(args.file).read_text(encoding="utf-8"))["items"]
    for it in items:
        print(f"== {it['id']}  signed={'yes' if it.get('reviewed_by') else 'NO'}")
        print(f"   Q: {it['question']}")
        for kind in ("gold_sql", "naive_sql"):
            if not it.get(kind):
                continue
            cols, rows = run(it["role"], it[kind])
            print(f"   {kind}: {len(rows)} rows, columns={cols}")
            for r in rows[: args.show]:
                print(f"      {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

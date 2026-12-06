"""Generate the local BIRD semantic files data/bird/semantic/<db_id>.yaml (git-ignored, decision S2-5).

Read-only: connects as bird_ro. Prints, per database, the file's sha256, the rendered schema size and the
description / column mismatches.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird import catalog  # noqa: E402
from data_agent.bird.data import tables_by_db  # noqa: E402
from data_agent.bird.lock import load_lock  # noqa: E402
from data_agent.config import load_settings  # noqa: E402


def main() -> int:
    s = load_settings()
    lock = load_lock()
    tables = tables_by_db(lock)
    with psycopg.connect(host=s.pg_host, port=s.pg_port, dbname="bird", user="bird_ro",
                         password=s.password("bird_ro").get(), connect_timeout=10) as conn:
        conn.read_only = True
        conn.execute("SET statement_timeout = 30000")
        total = {"description_without_column": [], "column_without_description": []}
        for db in sorted(tables):
            doc, report = catalog.generate(conn, db, tables[db], lock)
            conn.rollback()
            p = catalog.write(doc)
            text = catalog.from_doc(doc, tables[db]).render()
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            ncols = sum(len(t["columns"]) for t in doc["tables"].values())
            print(f"{db}: {len(doc['tables'])} tables, {ncols} columns, schema text {len(text)} chars, "
                  f"sha256 {sha[:16]}")
            for k, v in report.items():
                total[k] += v
    for k, v in total.items():
        print(f"{k}: {len(v)} {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

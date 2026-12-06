"""Apply db/30_meta_schema.sql to agent_meta as meta_rw (the owner): no superuser needed.

The file is non-destructive (CREATE ... IF NOT EXISTS, ADD COLUMN IF NOT EXISTS), so this only adds
what a newer version of the file introduced. setup_db.ps1 runs the same file on a full setup.
"""
from __future__ import annotations

import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.config import load_settings  # noqa: E402

SQL = Path(__file__).resolve().parents[1] / "db" / "30_meta_schema.sql"


def main() -> int:
    s = load_settings()
    with psycopg.connect(host=s.pg_host, port=s.pg_port, dbname="agent_meta", user="meta_rw",
                         password=s.password("meta_rw").get(), connect_timeout=5) as conn:
        conn.execute(SQL.read_text(encoding="utf-8"))
        cols = [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'meta' "
            "AND table_name = 'eval_item' ORDER BY ordinal_position")]
    print(f"applied {SQL.name} as meta_rw; meta.eval_item columns: {', '.join(cols)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

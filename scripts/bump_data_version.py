"""Bump meta.data_version for a business database after a manual data change (invalidates the result cache).

    python scripts/bump_data_version.py olist

Runs as meta_rw (no superuser). setup_db.py bumps the version itself after each load.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.cache.result_cache import BUMP_SQL  # noqa: E402
from data_agent.config import load_settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dbname", choices=["olist", "olist_inj"])
    args = ap.parse_args(argv)
    s = load_settings()
    with psycopg.connect(host=s.pg_host, port=s.pg_port, dbname="agent_meta", user="meta_rw",
                         password=s.password("meta_rw").get(), connect_timeout=5) as conn:
        version = conn.execute(BUMP_SQL, (args.dbname,)).fetchone()[0]
    print(f"meta.data_version[{args.dbname}] = {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

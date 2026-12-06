"""Build the column value indexes for configuration A+V (no LLM, read-only accounts only).

    python scripts/build_value_index.py --bird [--db california_schools ...]   # as bird_ro, data/bird/values/
    python scripts/build_value_index.py --olist                                # as agent_sp, data/values/

Prints per database: columns, distinct values, skipped RLS tables and wide columns, seconds, file size and
sha256. Both output directories are git-ignored (derived from licensed data).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_agent.bird import value_index as bv  # noqa: E402
from data_agent.bird.data import tables_by_db  # noqa: E402
from data_agent.bird.lock import load_lock  # noqa: E402
from data_agent.bird.policy import BIRD_SCHEMA  # noqa: E402
from data_agent.config import load_settings, resolve_role  # noqa: E402
from data_agent.values import olist as ov  # noqa: E402
from data_agent.values.build import build  # noqa: E402
from data_agent.values.index import write_index  # noqa: E402


def _connect(settings, dbname: str, account: str) -> psycopg.Connection:  # type: ignore[no-untyped-def]
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname=dbname, user=account,
                           password=settings.password(account).get(), connect_timeout=10,
                           application_name="data_agent_value_index")


def _report(name: str, path: Path, sha: str, rep: dict) -> None:  # type: ignore[type-arg]
    print(f"{name}: {rep['columns']} columns, {rep['values']:,} values, {rep['seconds']} s, "
          f"{path.stat().st_size / 1e6:.2f} MB, sha256 {sha[:16]}; "
          f"RLS tables skipped {rep['rls_tables_skipped']}; wide columns skipped {len(rep['wide_columns_skipped'])}",
          flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--bird", action="store_true")
    g.add_argument("--olist", action="store_true")
    ap.add_argument("--db", nargs="*", help="BIRD db_ids (default: all)")
    args = ap.parse_args()
    settings = load_settings()
    if args.bird:
        lock = load_lock()
        tables = tables_by_db(lock)
        sha = bv.data_sha256(lock)
        for db in args.db or sorted(tables):
            with _connect(settings, "bird", bv.ACCOUNT) as conn:
                index, rep = build(conn, db=db, schema=BIRD_SCHEMA, data_sha256=sha, tables=tables[db],
                                   expected_user=bv.ACCOUNT)
            path = bv.path_for(db)
            _report(db, path, write_index(index.to_doc(), path), rep)
    else:
        account = resolve_role(ov.BUILD_ROLE)
        with _connect(settings, ov.DB, account) as conn:
            index, rep = build(conn, db=ov.DB, schema=ov.SCHEMA, data_sha256=ov.data_sha256(), expected_user=account)
        _report(ov.DB, ov.INDEX_PATH, write_index(index.to_doc(), ov.INDEX_PATH), rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())

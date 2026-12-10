"""Build a column value index from the database, read-only (docs/value_hints_design.md sections 2.1, 3.2).

Rules enforced here, not left to the caller:
- the building account must be an ordinary login: not a superuser, not BYPASSRLS, not the owner (or a
  member of the owner role) of any table in the schema, and session_user = current_user (no SET ROLE).
  Owners and BYPASSRLS accounts see rows that row-level security hides from the agent roles.
- tables with row-level security enabled (pg_class.relrowsecurity) are skipped, read from the catalog at
  build time, never from a hard-coded list. include_rls_tables=True exists only for the leak test's
  positive control; an index built that way is marked in its header and load_index refuses it.
- text / varchar / char columns only; columns whose average width exceeds PARAMS["max_avg_bytes"] are
  free text and skipped.
- every query runs in a READ ONLY transaction with a 30 s statement timeout.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Iterable

import psycopg
from psycopg import sql as pgsql

from data_agent.values.index import FORMAT, PARAMS, ColumnValues, ValueIndex

TEXT_TYPES = ("text", "character varying", "character")
TIMEOUT_MS = 30_000


class UnsafeAccount(PermissionError):
    pass


def check_account(conn: psycopg.Connection, schema: str) -> str:
    """Return session_user, or raise UnsafeAccount."""
    su, cu, sup, bypass = conn.execute(
        "SELECT session_user, current_user, r.rolsuper, r.rolbypassrls FROM pg_roles r WHERE r.rolname = current_user"
    ).fetchone()
    if su != cu:
        raise UnsafeAccount(f"session_user {su} != current_user {cu}: build without SET ROLE")
    if sup:
        raise UnsafeAccount(f"{cu} is a superuser: superusers bypass row-level security")
    if bypass:
        raise UnsafeAccount(f"{cu} has BYPASSRLS")
    owned = conn.execute(
        """SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relkind IN ('r', 'p') AND pg_has_role(current_user, c.relowner, 'MEMBER')
            ORDER BY 1""", (schema,)).fetchall()
    if owned:
        raise UnsafeAccount(f"{cu} owns (or is a member of the owner of) {[r[0] for r in owned][:5]}: "
                            "table owners bypass row-level security unless it is forced")
    return su


def _tables(conn: psycopg.Connection, schema: str) -> dict[str, bool]:
    """table -> relrowsecurity."""
    return dict(conn.execute(
        """SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relkind IN ('r', 'p') ORDER BY 1""", (schema,)).fetchall())


def _text_columns(conn: psycopg.Connection, schema: str, table: str) -> list[str]:
    return [r[0] for r in conn.execute(
        """SELECT column_name FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s AND data_type = ANY(%s) ORDER BY ordinal_position""",
        (schema, table, list(TEXT_TYPES))).fetchall()]


def build(conn: psycopg.Connection, *, db: str, schema: str, data_sha256: str,
          tables: Iterable[str] | None = None, expected_user: str | None = None,
          include_rls_tables: bool = False) -> tuple[ValueIndex, dict[str, Any]]:
    """(index, report). conn: a connection of the building account (not in autocommit); any open transaction
    is rolled back, then the connection is set read-only."""
    conn.rollback()
    conn.read_only = True
    user = check_account(conn, schema)
    if expected_user is not None and user != expected_user:
        raise UnsafeAccount(f"connected as {user}, this index must be built by {expected_user}")
    conn.rollback()
    all_tables = _tables(conn, schema)
    wanted = list(tables) if tables is not None else list(all_tables)
    missing = [t for t in wanted if t not in all_tables]
    if missing:
        raise ValueError(f"tables {missing} not in schema {schema}")
    t0 = time.perf_counter()
    cols: list[ColumnValues] = []
    report: dict[str, Any] = {"rls_tables_skipped": [], "wide_columns_skipped": [], "columns": 0, "values": 0}
    for t in wanted:
        if all_tables[t] and not include_rls_tables:
            report["rls_tables_skipped"].append(t)
            continue
        for c in _text_columns(conn, schema, t):
            ident = {"c": pgsql.Identifier(c), "s": pgsql.Identifier(schema), "t": pgsql.Identifier(t)}
            with conn.transaction():
                conn.execute(pgsql.SQL("SET LOCAL statement_timeout = {}").format(pgsql.Literal(TIMEOUT_MS)))
                avg = conn.execute(pgsql.SQL("SELECT avg(octet_length({c}))::float8 FROM {s}.{t}").format(**ident)
                                   ).fetchone()[0]
                if avg is None:
                    continue           # no non-null values
                if avg > PARAMS["max_avg_bytes"]:
                    report["wide_columns_skipped"].append(f"{t}.{c} ({avg:.0f} B)")
                    continue
                rows = conn.execute(pgsql.SQL(
                    "SELECT {c}::text AS v, count(*) FROM {s}.{t} WHERE {c} IS NOT NULL GROUP BY 1").format(**ident)
                ).fetchall()
            rows.sort(key=lambda r: (-r[1], r[0]))
            cols.append(ColumnValues(t, c, [r[0] for r in rows], [int(r[1]) for r in rows], round(avg, 2)))
            report["columns"] += 1
            report["values"] += len(rows)
    report["seconds"] = round(time.perf_counter() - t0, 1)
    header = {"format": FORMAT, "db": db, "schema": schema, "data_sha256": data_sha256, "session_user": user,
              "include_rls_tables": include_rls_tables, "max_avg_bytes": PARAMS["max_avg_bytes"],
              "text_types": list(TEXT_TYPES), "tables": wanted, "rls_tables_skipped": report["rls_tables_skipped"],
              "wide_columns_skipped": report["wide_columns_skipped"],
              "columns": [f"{c.table}.{c.column}" for c in cols],
              "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return ValueIndex(header, cols), report

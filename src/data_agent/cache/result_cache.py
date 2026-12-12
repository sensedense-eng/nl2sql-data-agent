"""Result cache (stage 4 U3; design §1.5, stage4_plan "U3 设计").

Key: sha256(database | login account | normalized SQL | data version | LIMIT policy). The normalized SQL is the
statement the guard produced (the one that runs), so layout, keyword case, comments and quoting differences
collapse; semantically equal SQL with a different tree (aliases, join order) does not, nor does a different
case of unquoted identifiers (OLIST.orders), which the guard keeps as written. The login account, not the
role name, is in the key, so each RLS scope has its own entries: agent_sp never reads what agent_hq stored.
Only successful results (ok / empty) are stored, up to MAX_ROWS rows and MAX_BYTES of JSON. Entries expire after
the TTL (default 10 minutes, CACHE_TTL_S) or when meta.data_version changes. The cache never stores LLM output.
Any cache failure is a miss: the query then runs normally.
"""
from __future__ import annotations

import base64
import datetime as dt
import decimal
import hashlib
import json
import uuid
from typing import Any, Sequence

from psycopg.types.json import Jsonb

from data_agent.config import Settings

DEFAULT_TTL_S = 600
MAX_ROWS = 1000
MAX_BYTES = 2 * 1024 * 1024
PURGE_BATCH = 50
BUMP_SQL = ("INSERT INTO meta.data_version (dbname, version, loaded_at) VALUES (%s, 1, now()) "
            "ON CONFLICT (dbname) DO UPDATE SET version = meta.data_version.version + 1, loaded_at = now() "
            "RETURNING version")


def encode(v: Any) -> Any:
    """A cell as JSON that decode() turns back into an equal value of the same type."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return {"f": repr(v)}                       # keeps nan / inf and the exact value
    if isinstance(v, decimal.Decimal):
        return {"d": str(v)}
    if isinstance(v, dt.datetime):
        return {"ts": v.isoformat()}
    if isinstance(v, dt.date):
        return {"date": v.isoformat()}
    if isinstance(v, dt.time):
        return {"time": v.isoformat()}
    if isinstance(v, dt.timedelta):
        return {"td": [v.days, v.seconds, v.microseconds]}
    if isinstance(v, uuid.UUID):
        return {"uuid": str(v)}
    if isinstance(v, (bytes, bytearray, memoryview)):
        return {"b": base64.b64encode(bytes(v)).decode()}
    if isinstance(v, (list, tuple)):
        return {"a": [encode(x) for x in v]}
    raise TypeError(f"no cache encoding for {type(v).__name__}")


def decode(v: Any) -> Any:
    if not isinstance(v, dict):
        return v
    (tag, x), = v.items()
    return {"f": float, "d": decimal.Decimal, "ts": dt.datetime.fromisoformat, "date": dt.date.fromisoformat,
            "time": dt.time.fromisoformat, "td": lambda p: dt.timedelta(days=p[0], seconds=p[1], microseconds=p[2]),
            "uuid": uuid.UUID, "b": base64.b64decode, "a": lambda a: [decode(y) for y in a]}[tag](x)


def cache_key(dbname: str, account: str, sql: str, version: int, limit_policy: str) -> str:
    return hashlib.sha256("\x1f".join([dbname, account, sql, str(version), limit_policy]).encode()).hexdigest()


class ResultCache:
    def __init__(self, settings: Settings, *, ttl_s: int | None = None, max_rows: int = MAX_ROWS,
                 max_bytes: int = MAX_BYTES):
        from psycopg_pool import ConnectionPool
        self.ttl_s = int(ttl_s if ttl_s is not None else settings.service_value("CACHE_TTL_S", DEFAULT_TTL_S))
        self.max_rows, self.max_bytes = max_rows, max_bytes
        self._pool = ConnectionPool(
            kwargs=dict(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                        password=settings.password("meta_rw").get(), connect_timeout=5, autocommit=True),
            min_size=0, max_size=4, open=True, timeout=5, name="cache-meta")
        self.last_error: str | None = None

    def config(self) -> dict[str, Any]:
        return {"ttl_s": self.ttl_s, "max_rows": self.max_rows, "max_bytes": self.max_bytes}

    def close(self) -> None:
        self._pool.close()

    def _version(self, conn: Any, dbname: str) -> int:
        row = conn.execute("SELECT version FROM meta.data_version WHERE dbname = %s", (dbname,)).fetchone()
        return int(row[0]) if row else 0

    def _note(self, e: Exception) -> None:
        self.last_error = f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"

    def get(self, dbname: str, account: str, sql: str, limit_policy: str) -> dict[str, Any] | None:
        """{'key', 'columns', 'rows', 'truncated'} for a live entry, else None (a miss)."""
        try:
            with self._pool.connection() as conn:
                key = cache_key(dbname, account, sql, self._version(conn, dbname), limit_policy)
                row = conn.execute(
                    """UPDATE meta.query_cache SET hit_count = hit_count + 1
                       WHERE cache_key = %s AND expires_at > now() RETURNING result""", (key,)).fetchone()
            if row is None:
                return None
            res = row[0]
            return {"key": key, "columns": res["columns"], "truncated": res["truncated"],
                    "rows": [tuple(decode(v) for v in r) for r in res["rows"]]}
        except Exception as e:  # noqa: BLE001 - a cache failure is a miss
            self._note(e)
            return None

    def put(self, dbname: str, account: str, sql: str, limit_policy: str, columns: Sequence[str],
            rows: Sequence[Sequence[Any]], truncated: bool) -> str | None:
        """Store a successful result; returns the key, or None when not stored (too big, unencodable, error)."""
        if len(rows) > self.max_rows:
            return None
        try:
            result = {"columns": list(columns), "truncated": truncated,
                      "rows": [[encode(v) for v in r] for r in rows]}
            if len(json.dumps(result, ensure_ascii=False).encode()) > self.max_bytes:
                return None
            with self._pool.connection() as conn:
                key = cache_key(dbname, account, sql, self._version(conn, dbname), limit_policy)
                conn.execute(
                    """INSERT INTO meta.query_cache (cache_key, dbname, role, normalized_sql, result, row_count,
                                                      created_at, expires_at, hit_count)
                       VALUES (%s, %s, %s, %s, %s, %s, now(), now() + make_interval(secs => %s), 0)
                       ON CONFLICT (cache_key) DO UPDATE SET result = EXCLUDED.result,
                           row_count = EXCLUDED.row_count, created_at = now(), expires_at = EXCLUDED.expires_at,
                           hit_count = 0""",
                    (key, dbname, account, sql, Jsonb(result), len(rows), self.ttl_s))
                conn.execute("""DELETE FROM meta.query_cache WHERE cache_key IN (
                                    SELECT cache_key FROM meta.query_cache WHERE expires_at <= now() LIMIT %s)""",
                             (PURGE_BATCH,))
            return key
        except Exception as e:  # noqa: BLE001
            self._note(e)
            return None

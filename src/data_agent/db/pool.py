"""Connection pools per (database, login account) (design §1.1 db, stage 4 U2 / F6).

One pool per pair; a pool only ever opens connections as its own account, and there is no way to ask
the registry for "any connection": callers name the account (via the application role) and the database.

Safety on every hand-out and return:
- configure (new connection): read_only = True, so psycopg opens every transaction with BEGIN READ ONLY;
- check (every hand-out): SELECT session_user must equal the pool's account, else the connection is
  discarded (a second guard against connections crossing roles; RLS depends on session_user, design §2.3);
- reset (every return): DISCARD ALL in autocommit, which drops any session-level SET, temporary object and
  server-side prepared statement. psycopg clears its client-side prepared-statement cache on ROLLBACK and
  on DISCARD ALL (psycopg/_preparing.py), and the executor rolls back after every query, so the client
  never refers to a statement the server has dropped (tested in tests/integration/test_pool.py, S4-6).
"""
from __future__ import annotations

import threading
from typing import Any

import psycopg
from psycopg_pool import ConnectionPool

from data_agent.config import Settings

DEFAULT_MAX_SIZE = 4
DEFAULT_GET_TIMEOUT_S = 10.0


class PoolIdentityError(psycopg.OperationalError):
    """A pooled connection's session_user is not the pool's account."""


def _configure(conn: psycopg.Connection) -> None:
    conn.read_only = True


def _reset(conn: psycopg.Connection) -> None:
    conn.autocommit = True      # DISCARD ALL cannot run inside a transaction block
    try:
        conn.execute("DISCARD ALL")
    finally:
        conn.autocommit = False


def _checker(account: str):
    def check(conn: psycopg.Connection) -> None:
        user = conn.execute("SELECT session_user").fetchone()[0]  # type: ignore[index]
        conn.rollback()
        if user != account or not conn.read_only:
            raise PoolIdentityError(f"pooled connection is {user!r}, expected {account!r}")
    return check


class Pools:
    """Process-wide registry of pools, keyed by (dbname, account). Thread-safe."""

    def __init__(self, settings: Settings, *, max_size: int | None = None,
                 get_timeout_s: float = DEFAULT_GET_TIMEOUT_S):
        self._settings = settings
        self.max_size = max_size or int(settings.service_value("POOL_MAX_SIZE", str(DEFAULT_MAX_SIZE)))
        self.get_timeout_s = get_timeout_s
        self._pools: dict[tuple[str, str], ConnectionPool] = {}
        self._lock = threading.Lock()

    def get(self, account: str, dbname: str) -> ConnectionPool:
        key = (dbname, account)
        with self._lock:
            pool = self._pools.get(key)
            if pool is None:
                s = self._settings
                kwargs: dict[str, Any] = {
                    "host": s.pg_host, "port": s.pg_port, "dbname": dbname, "user": account,
                    "password": s.password(account).get(), "application_name": "data_agent",
                    "connect_timeout": 10}
                pool = ConnectionPool(
                    kwargs=kwargs, min_size=0, max_size=self.max_size, open=False,
                    configure=_configure, reset=_reset, check=_checker(account),
                    timeout=self.get_timeout_s, name=f"{dbname}:{account}")
                pool.open(wait=False)
                self._pools[key] = pool
            return pool

    def keys(self) -> list[tuple[str, str]]:
        with self._lock:
            return sorted(self._pools)

    def close(self) -> None:
        with self._lock:
            pools, self._pools = list(self._pools.values()), {}
        for p in pools:
            p.close()

    def __enter__(self) -> "Pools":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

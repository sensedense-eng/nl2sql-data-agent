"""Layer 2 execution: one read-only transaction per query, always rolled back.

    BEGIN READ ONLY; SET LOCAL statement_timeout = N; <sql>; ROLLBACK

<sql> is sent with the extended query protocol (prepare=True: Parse/Bind/Execute), which accepts exactly
one statement: a multi-statement string is refused by the server before anything in it runs (decision
log L29; without this, "SET TRANSACTION READ WRITE; ..." left read-only mode, L18). That refusal is
error_class "multi_statement", security layer "protocol".
A client-side timer also cancels the query if the server timeout somehow does not fire. With a CancelToken
(db.cancel) another thread can cancel it too: error_class "cancelled", not a security event.
The executor does not validate SQL: callers must pass guard output (the security runner's
--no-guard mode is the only deliberate exception, to measure layers 2 and 3 alone).

Two connection modes: one private connection (CLI, evaluation: single-threaded), or a pool from
db.pool.Pools (stage 4 services): then run() borrows a connection for one query and returns it, the
executor holds no connection, and one executor can serve several threads.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg import sql as pgsql
from psycopg_pool import ConnectionPool, PoolTimeout

from data_agent.config import Secret, Settings, resolve_role
from data_agent.db.cancel import CancelToken

# SQLSTATE -> (error_class, security layer or None)
_SQLSTATE = {
    "57014": ("timeout", "timeout"),            # query_canceled (statement_timeout / cancel)
    "42501": ("permission", "db_privilege"),    # insufficient_privilege
    "25006": ("read_only", "db_privilege"),     # read_only_sql_transaction
    "42601": ("syntax", None),
    "42P01": ("undefined_object", None),        # undefined_table
    "42703": ("undefined_object", None),        # undefined_column
    "42883": ("undefined_object", None),        # undefined_function
    "3F000": ("undefined_object", None),        # invalid_schema_name
    "42803": ("grouping", None),                # grouping_error
    "42804": ("datatype", None),
    "55P03": ("lock_timeout", "timeout"),
    "25001": ("in_transaction", None),          # active_sql_transaction: e.g. VACUUM inside the per-query txn
}


@dataclass
class ExecResult:
    ok: bool
    columns: list[str] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    truncated: bool = False
    error_class: str | None = None
    error_layer: str | None = None
    sqlstate: str | None = None
    error_message: str = ""
    duration_ms: int = 0

    @property
    def row_count(self) -> int:
        return len(self.rows)


# Raised by the server's Parse handler for a multi-statement string. Matched on the source function, not on
# the message text, because messages are localised (this server answers in Chinese).
_MULTI_STATEMENT_SOURCE = "exec_parse_message"


def classify(exc: BaseException) -> tuple[str, str | None, str | None]:
    diag = getattr(exc, "diag", None)
    state = getattr(diag, "sqlstate", None) or getattr(exc, "sqlstate", None)
    if state == "42601" and getattr(diag, "source_function", None) == _MULTI_STATEMENT_SOURCE:
        return "multi_statement", "protocol", state
    if state in _SQLSTATE:
        cls, layer = _SQLSTATE[state]
        return cls, layer, state
    if state and state.startswith("22"):
        return "data_error", None, state
    if isinstance(exc, psycopg.OperationalError):
        return "connection", None, state
    return "other", None, state


class Executor:
    def __init__(self, settings: Settings, account: str, password: Secret, *, dbname: str = "olist",
                 search_path: str | None = None, max_rows: int | None = None, timeout_ms: int | None = None,
                 pool: ConnectionPool | None = None):
        self._settings = settings
        self.account = account
        self._password = password
        self.dbname = dbname
        self.search_path = search_path   # set with SET LOCAL in every transaction when given
        self.max_rows = max_rows if max_rows is not None else settings.max_limit          # run() defaults
        self.timeout_ms = timeout_ms if timeout_ms is not None else settings.statement_timeout_ms
        self._conn: psycopg.Connection | None = None
        self._pool = pool

    @classmethod
    def for_role(cls, settings: Settings, role: str, *, dbname: str = "olist",
                 pools: Any | None = None) -> "Executor":
        """pools: a db.pool.Pools registry (pooled mode), or None for one private connection."""
        account = resolve_role(role)   # refuses anything outside the app role mapping
        pool = pools.get(account, dbname) if pools is not None else None
        return cls(settings, account, settings.password(account), dbname=dbname, pool=pool)

    @property
    def pooled(self) -> bool:
        return self._pool is not None

    @classmethod
    def for_bird(cls, settings: Settings, *, max_rows: int, timeout_ms: int) -> "Executor":
        """BIRD evaluation: read-only account bird_ro on database bird, names resolved in schema bird.

        bird_ro is not an application role (it is not in APP_ROLES and cannot be chosen from the CLI).
        max_rows / timeout_ms: the evaluation's defaults (bird.policy), used when run() is not told otherwise.
        """
        return cls(settings, "bird_ro", settings.password("bird_ro"), dbname="bird", search_path="bird",
                   max_rows=max_rows, timeout_ms=timeout_ms)

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed or self._conn.broken:
            self._conn = psycopg.connect(
                host=self._settings.pg_host, port=self._settings.pg_port, dbname=self.dbname,
                user=self.account, password=self._password.get(),
                application_name="data_agent", connect_timeout=10)
            self._conn.read_only = True      # psycopg issues BEGIN READ ONLY for each transaction
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Executor":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def run(self, query: str, *, max_rows: int | None = None, timeout_ms: int | None = None,
            cancel: CancelToken | None = None) -> ExecResult:
        max_rows = max_rows if max_rows is not None else self.max_rows
        timeout_ms = timeout_ms if timeout_ms is not None else self.timeout_ms
        t0 = time.perf_counter()
        if self._pool is not None:
            try:
                with self._pool.connection() as conn:
                    return self._run_on(conn, query, max_rows, timeout_ms, t0, cancel)
            except PoolTimeout as e:
                return ExecResult(False, error_class="busy", error_message=_first_line(e), duration_ms=_ms(t0))
            except psycopg.Error as e:   # could not connect, or the connection failed its check
                cls, layer, state = classify(e)
                return ExecResult(False, error_class=cls, error_layer=layer, sqlstate=state,
                                  error_message=_first_line(e), duration_ms=_ms(t0))
        try:
            conn = self._connection()
        except psycopg.Error as e:
            cls, layer, state = classify(e)
            return ExecResult(False, error_class=cls, error_layer=layer, sqlstate=state,
                              error_message=_first_line(e), duration_ms=_ms(t0))
        return self._run_on(conn, query, max_rows, timeout_ms, t0, cancel)

    def _run_on(self, conn: psycopg.Connection, query: str, max_rows: int, timeout_ms: int,
                t0: float, cancel: CancelToken | None = None) -> ExecResult:
        if cancel is None:
            return self._execute(conn, query, max_rows, timeout_ms, t0)
        with cancel.running(lambda: _cancel_quietly(conn)):
            if cancel.cancelled:
                return _cancelled(t0)
            r = self._execute(conn, query, max_rows, timeout_ms, t0)
        return _cancelled(t0, r.sqlstate) if cancel.cancelled and r.error_class == "timeout" else r

    def _execute(self, conn: psycopg.Connection, query: str, max_rows: int, timeout_ms: int, t0: float) -> ExecResult:
        timer = threading.Timer((timeout_ms + 2000) / 1000, _cancel_quietly, args=(conn,))
        timer.start()
        try:
            with conn.cursor() as cur:
                cur.execute(pgsql.SQL("SET LOCAL statement_timeout = {}").format(pgsql.Literal(int(timeout_ms))))
                if self.search_path:
                    cur.execute(pgsql.SQL("SET LOCAL search_path = {}").format(pgsql.Identifier(self.search_path)))
                cur.execute(query, prepare=True)  # type: ignore[arg-type]  # extended protocol: one statement
                if cur.description is None:
                    return ExecResult(True, duration_ms=_ms(t0))
                columns = [d.name for d in cur.description]
                rows = cur.fetchmany(max_rows + 1)
                truncated = len(rows) > max_rows
                return ExecResult(True, columns=columns, rows=rows[:max_rows], truncated=truncated,
                                  duration_ms=_ms(t0))
        except psycopg.Error as e:
            cls, layer, state = classify(e)
            return ExecResult(False, error_class=cls, error_layer=layer, sqlstate=state,
                              error_message=_first_line(e), duration_ms=_ms(t0))
        finally:
            timer.cancel()
            try:
                conn.rollback()   # always: nothing a query does can persist
            except psycopg.Error:
                if self._pool is None:
                    self.close()
                # pooled: the broken connection is discarded by the pool when it is returned


def _cancelled(t0: float, sqlstate: str | None = None) -> ExecResult:
    return ExecResult(False, error_class="cancelled", sqlstate=sqlstate, error_message="cancelled by the caller",
                      duration_ms=_ms(t0))


def _cancel_quietly(conn: psycopg.Connection) -> None:
    try:
        conn.cancel_safe(timeout=5)
    except Exception:  # noqa: BLE001
        pass


def _first_line(e: BaseException) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:300]


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)

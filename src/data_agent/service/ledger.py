"""Service budget ledger in meta.llm_spend, shared by every API, worker and MCP process (S4-20).

One row per model call. Before a call, reserve() writes the most the call can cost; after it, settle() replaces that
by the measured cost. The budget counts the cost of settled calls plus the reservations of the others, and
the check and the insert happen in one transaction under an advisory lock, so two processes cannot both
take the last of the budget: spent + reserved never exceeds the budget.

A call whose cost is unknown (timeout, dropped connection, crashed process, no usage in the reply) keeps its
reservation, because the provider may have charged for it. That can only over-count.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Protocol

import psycopg
from psycopg import sql

from data_agent.config import Settings

log = logging.getLogger("data_agent.service.ledger")
LOCK_KEY = 4_210_320          # advisory lock of the budget check, database agent_meta
WAIT_S = 10.0                 # how long to wait for reservations of running calls to be settled
_USED = ("SELECT coalesce(sum(cost_usd) FILTER (WHERE status = 'settled'), 0)::float8, "
         "coalesce(sum(reserved_usd) FILTER (WHERE status = 'reserved'), 0)::float8, "
         "coalesce(sum(reserved_usd) FILTER (WHERE status = 'unknown'), 0)::float8 "
         "FROM {} WHERE created_at >= %s::date")


class LedgerUnavailable(Exception):
    """The ledger cannot be read or written: no model call is made (fail closed)."""


@dataclass(frozen=True)
class Refused:
    spent: float              # settled cost and unknown calls
    in_flight: float          # reservations of calls still running


class Ledger(Protocol):
    def reserve(self, upper_usd: float, budget_usd: float, model: str | None) -> uuid.UUID | Refused: ...
    def settle(self, call_id: uuid.UUID, cost_usd: float | None) -> None: ...


class MetaLedger:
    def __init__(self, settings: Settings, *, source: str, since: str, wait_s: float = WAIT_S,
                 table: str = "llm_spend"):
        """since: a date, taken at midnight in the meta database's time zone (Asia/Shanghai here).
        table: tests use a copy, so they never touch the real budget."""
        self._settings, self.source, self.since, self.wait_s = settings, source, since, wait_s
        name = sql.Identifier("meta", table)
        self._used = sql.SQL(_USED).format(name)
        self._insert = sql.SQL("INSERT INTO {} (call_id, source, model, status, reserved_usd) "
                               "VALUES (%s, %s, %s, 'reserved', %s)").format(name)
        self._update = sql.SQL("UPDATE {} SET status = %s, cost_usd = %s, settled_at = now() "
                               "WHERE call_id = %s").format(name)

    def _connect(self) -> psycopg.Connection:
        s = self._settings
        return psycopg.connect(host=s.pg_host, port=s.pg_port, dbname="agent_meta", user="meta_rw",
                               password=s.password("meta_rw").get(), connect_timeout=5)

    def used(self) -> Refused:
        with self._connect() as conn:
            settled, reserved, unknown = conn.execute(self._used, (self.since,)).fetchone()  # type: ignore[misc]
        return Refused(settled + unknown, reserved)

    def _try(self, upper_usd: float, budget_usd: float, model: str | None) -> uuid.UUID | Refused:
        with self._connect() as conn:          # one transaction: lock, sum, insert, commit
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            settled, reserved, unknown = conn.execute(self._used, (self.since,)).fetchone()  # type: ignore[misc]
            if settled + unknown + reserved + upper_usd > budget_usd:
                return Refused(settled + unknown, reserved)
            call_id = uuid.uuid4()
            conn.execute(self._insert, (call_id, self.source, model, upper_usd))
        return call_id

    def reserve(self, upper_usd: float, budget_usd: float, model: str | None) -> uuid.UUID | Refused:
        """The id of the reservation, or Refused. When only the reservations of running calls are in the way, wait
        for them: they are upper bounds and shrink to the real cost (about a tenth or less) when settled."""
        deadline = time.monotonic() + self.wait_s
        try:
            while True:
                r = self._try(upper_usd, budget_usd, model)
                if isinstance(r, uuid.UUID) or r.spent + upper_usd > budget_usd or time.monotonic() >= deadline:
                    return r
                time.sleep(0.2)
        except psycopg.errors.UndefinedTable:
            log.error("meta.llm_spend is missing: run scripts/migrate_meta.py")
            raise LedgerUnavailable("budget ledger missing") from None
        except psycopg.Error as e:
            log.error("budget ledger unavailable: %s", type(e).__name__)
            raise LedgerUnavailable("budget ledger unavailable") from None

    def settle(self, call_id: uuid.UUID, cost_usd: float | None) -> None:
        """Measured cost (0.0 = not charged), or None = unknown: the reservation stays as the cost."""
        try:
            with self._connect() as conn:
                conn.execute(self._update, ("unknown" if cost_usd is None else "settled", cost_usd, call_id))
        except psycopg.Error as e:             # the reservation stays: over-counted, never under
            log.error("call %s not settled: %s", call_id, type(e).__name__)

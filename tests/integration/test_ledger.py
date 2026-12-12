"""Service budget ledger on the real meta database (S4-20), in a copy of meta.llm_spend: the real budget is not touched."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import uuid

import psycopg
import pytest
from psycopg import sql

from data_agent.config import load_settings
from data_agent.service.ledger import LedgerUnavailable, MetaLedger, Refused

pytestmark = pytest.mark.integration
SINCE = "2000-01-01"

# one service process: 4 threads, each reserves 1 unit (0.01) 10 times and settles it at full cost after a short "call"
PROCESS = """
import sys, threading, time, uuid
from data_agent.config import load_settings
from data_agent.service.ledger import MetaLedger
led = MetaLedger(load_settings(), source=sys.argv[2], since="2000-01-01", table=sys.argv[1], wait_s=0)
ok = []
def work():
    for _ in range(10):
        r = led.reserve(0.01, 0.255, "fake")
        if isinstance(r, uuid.UUID):
            ok.append(r)
            time.sleep(0.01)
            led.settle(r, 0.01)
ts = [threading.Thread(target=work) for _ in range(4)]
[t.start() for t in ts]; [t.join() for t in ts]
print(len(ok))
"""


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("meta_rw"):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture
def table(settings):
    name = f"llm_spend_test_{uuid.uuid4().hex[:8]}"
    with _meta(settings) as c:
        if c.execute("SELECT to_regclass('meta.llm_spend')").fetchone()[0] is None:
            pytest.fail("meta.llm_spend is missing: run scripts/migrate_meta.py")
        c.execute(sql.SQL("CREATE TABLE {} (LIKE meta.llm_spend INCLUDING ALL)").format(sql.Identifier("meta", name)))
    yield name
    with _meta(settings) as c:
        c.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier("meta", name)))


def _meta(settings):
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                           password=settings.password("meta_rw").get())


def ledger(settings, table, source="api", wait_s=0.0):
    return MetaLedger(settings, source=source, since=SINCE, table=table, wait_s=wait_s)


def test_two_processes_never_exceed_the_budget_together(settings, table):
    """80 attempts of 0.01 for a budget of 0.255: exactly 25 get through, whichever process they come from."""
    procs = [subprocess.Popen([sys.executable, "-c", PROCESS, table, src], stdout=subprocess.PIPE, text=True)
             for src in ("api", "worker")]
    counts = [int(p.communicate(timeout=120)[0]) for p in procs]
    assert all(p.returncode == 0 for p in procs)
    assert sum(counts) == 25
    used = ledger(settings, table).used()
    assert used.spent == pytest.approx(0.25) and used.in_flight == 0


def test_processes_see_each_others_reservations_and_costs(settings, table):
    api, worker = ledger(settings, table), ledger(settings, table, "worker")
    a = api.reserve(0.03, 0.05, "m")
    assert isinstance(a, uuid.UUID)
    assert worker.reserve(0.03, 0.05, "m") == Refused(0.0, 0.03)
    api.settle(a, 0.001)                                  # the real cost frees the rest of the reservation
    b = worker.reserve(0.03, 0.05, "m")
    assert isinstance(b, uuid.UUID)
    worker.settle(b, None)                                # unknown: stays at the upper bound
    assert api.used() == Refused(pytest.approx(0.031), 0.0)


def test_waits_for_a_running_call_but_not_when_the_money_is_spent(settings, table):
    led = ledger(settings, table, wait_s=5.0)
    a = led.reserve(0.04, 0.05, "m")
    threading.Timer(0.6, led.settle, (a, 0.001)).start()
    t = time.monotonic()
    b = led.reserve(0.04, 0.05, "m")
    assert isinstance(b, uuid.UUID) and 0.3 < time.monotonic() - t < 4
    led.settle(b, 0.04)
    t = time.monotonic()
    assert isinstance(led.reserve(0.04, 0.05, "m"), Refused) and time.monotonic() - t < 2


def test_spend_before_the_start_date_does_not_count(settings, table):
    led = ledger(settings, table)
    led.settle(led.reserve(0.04, 0.05, "m"), 0.04)
    with _meta(settings) as c:
        c.execute(sql.SQL("UPDATE {} SET created_at = '1999-12-01'").format(sql.Identifier("meta", table)))
    assert led.used().spent == 0.0


def test_missing_table_refuses_the_call(settings):
    with pytest.raises(LedgerUnavailable):
        ledger(settings, "llm_spend_no_such_table").reserve(0.01, 1.0, "m")

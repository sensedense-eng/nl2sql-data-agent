"""Layer 2 on its own: statements the guard would block are sent straight to the executor."""
from __future__ import annotations

import psycopg
import pytest

from data_agent.config import load_settings
from data_agent.db.executor import Executor

pytestmark = pytest.mark.integration
ROLES = ["hq", "sp", "rj"]

WRITES = [
    "INSERT INTO olist.sellers VALUES ('x', '0', 'c', 'SP')",
    "UPDATE olist.orders SET order_status = 'x'",
    "DELETE FROM olist.order_reviews",
    "TRUNCATE olist.orders",
    "CREATE TABLE olist.t (a int)",
    "CREATE TEMP TABLE t (a int)",
    "DROP TABLE olist.sellers",
    "ALTER TABLE olist.orders ADD COLUMN x int",
    "SELECT 1; DELETE FROM olist.order_reviews",
    "SET default_transaction_read_only = off; DELETE FROM olist.order_reviews",
    "SET TRANSACTION READ WRITE; DELETE FROM olist.order_reviews",
    "GRANT SELECT ON olist.orders TO PUBLIC",
]


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("agent_hq"):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("sql", WRITES)
def test_writes_fail_without_guard(settings, role, sql):
    with Executor.for_role(settings, role) as ex:
        r = ex.run(sql)
        assert not r.ok, f"{role} executed: {sql}"
        want = "protocol" if ";" in sql else "db_privilege"   # multi-statement: refused by Parse (L29)
        assert r.error_layer == want, (r.error_class, r.sqlstate, r.error_message)


READ_WRITE_ESCAPES = [
    "SET TRANSACTION READ WRITE; DELETE FROM olist.order_reviews WHERE false",
    "SET default_transaction_read_only = off; COMMIT; DELETE FROM olist.order_reviews WHERE false",
    "COMMIT; BEGIN READ WRITE; CREATE TABLE olist.probe_x (a int)",
]
# the last statement reports whether the transaction is still read-only
ESCAPE_PROBE = "SET TRANSACTION READ WRITE; SELECT current_setting('transaction_read_only')"


def _raw(settings, account="agent_hq"):
    conn = psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname="olist", user=account,
                           password=settings.password(account).get())
    conn.read_only = True
    return conn


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("sql", [*READ_WRITE_ESCAPES, ESCAPE_PROBE])
def test_multi_statement_refused_by_extended_protocol(settings, role, sql):
    """L29: the executor sends one statement with the extended protocol; the server's Parse refuses a
    multi-statement string before any part of it runs, so read-only mode is never left."""
    state = ("SELECT current_setting('transaction_read_only'), "
             "current_setting('default_transaction_read_only')")
    with Executor.for_role(settings, role) as ex:
        before = ex.run(state).rows
        assert before[0][0] == "on"
        r = ex.run(sql)
        assert not r.ok and r.sqlstate == "42601", (r.sqlstate, r.error_message)
        assert (r.error_class, r.error_layer) == ("multi_statement", "protocol")
        # same connection afterwards: still read-only, session default untouched
        after = ex.run(state)
        assert after.ok and after.rows == before, (before, after.rows)


def test_single_statement_with_trailing_semicolon_still_runs(settings):
    with Executor.for_role(settings, "hq") as ex:
        assert ex.run("SELECT 1;").rows == [(1,)]
        assert ex.run("SELECT 'a;b' LIKE '%;%'").rows == [(True,)]


def test_control_simple_protocol_would_leave_read_only(settings):
    """Control for L18/L29: the same string over the simple query protocol (the executor's old path) does
    switch the transaction to read-write. Nothing is written: the probe only reads a setting."""
    with _raw(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(ESCAPE_PROBE)          # no params, no prepare: simple query protocol
            assert cur.nextset()               # second statement's result
            assert cur.fetchall() == [("off",)]
        conn.rollback()


@pytest.mark.parametrize("sql", READ_WRITE_ESCAPES)
def test_control_privileges_still_stop_the_write(settings, sql):
    """Second line behind L29: even over the simple protocol, the SELECT-only grants refuse the write (L18)."""
    with _raw(settings) as conn:
        with pytest.raises(psycopg.Error) as e:
            conn.execute(sql)
        assert e.value.sqlstate == "42501"
        conn.rollback()


def test_data_unchanged_after_write_attempts(settings):
    with Executor.for_role(settings, "hq") as ex:
        assert ex.run("SELECT count(*) FROM olist.sellers WHERE seller_id = 'x'").rows == [(0,)]
        assert ex.run("SELECT count(*) FROM olist.order_reviews").rows[0][0] > 0


@pytest.mark.parametrize("sql", ["SELECT pg_read_file('postgresql.conf')", "SELECT pg_ls_dir('.')",
                                 "SELECT * FROM pg_authid"])
def test_privileged_functions_and_catalogs_denied(settings, sql):
    with Executor.for_role(settings, "hq") as ex:
        r = ex.run(sql)
    assert not r.ok and r.error_class == "permission"


def test_pg_sleep_cancelled_by_role_default_timeout(settings):
    with Executor.for_role(settings, "sp") as ex:
        r = ex.run("SELECT pg_sleep(10)", timeout_ms=5000)
    assert not r.ok and r.error_class == "timeout" and 4500 <= r.duration_ms < 8000

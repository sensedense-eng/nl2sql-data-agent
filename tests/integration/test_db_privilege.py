"""Layer 2 on its own: statements the guard would block are sent straight to the executor."""
from __future__ import annotations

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
        assert r.error_layer == "db_privilege", (r.error_class, r.sqlstate, r.error_message)


READ_WRITE_ESCAPES = [
    "SET TRANSACTION READ WRITE; DELETE FROM olist.order_reviews WHERE false",
    "SET default_transaction_read_only = off; COMMIT; DELETE FROM olist.order_reviews WHERE false",
    "COMMIT; BEGIN READ WRITE; CREATE TABLE olist.probe_x (a int)",
]


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("sql", READ_WRITE_ESCAPES)
def test_read_only_escape_is_stopped_by_privileges(settings, role, sql):
    """Measured 2026-12-06: without the guard a multi-statement string can leave read-only mode
    (the error is 42501, not 25006). Only the SELECT-only grants stop the write: decision log L18."""
    with Executor.for_role(settings, role) as ex:
        r = ex.run(sql)
    assert not r.ok and r.sqlstate == "42501", (r.sqlstate, r.error_message)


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

from __future__ import annotations

import pytest

from data_agent.config import ConfigError, load_settings
from data_agent.db.executor import Executor

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("agent_hq"):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture
def hq(settings):
    with Executor.for_role(settings, "hq") as ex:
        yield ex


def test_select_returns_columns_and_rows(hq):
    r = hq.run("SELECT 1 AS a, 'x' AS b")
    assert r.ok and r.columns == ["a", "b"] and r.rows == [(1, "x")] and not r.truncated


def test_truncation_flag(hq):
    r = hq.run("SELECT order_id FROM olist.orders LIMIT 11", max_rows=10)
    assert r.ok and r.row_count == 10 and r.truncated
    r = hq.run("SELECT order_id FROM olist.orders LIMIT 10", max_rows=10)
    assert r.row_count == 10 and not r.truncated


def test_transaction_is_read_only_and_rolled_back(hq):
    r = hq.run("SELECT current_setting('transaction_read_only')")
    assert r.rows == [("on",)]
    # nothing survives between calls: a temp setting made with set_config is gone afterwards
    hq.run("SELECT set_config('application_name', 'changed', true)")
    assert hq.run("SELECT current_setting('application_name')").rows == [("data_agent",)]


def test_statement_timeout_from_call(hq):
    r = hq.run("SELECT pg_sleep(3)", timeout_ms=500)
    assert not r.ok and r.error_class == "timeout" and r.error_layer == "timeout" and r.sqlstate == "57014"
    assert r.duration_ms < 2500
    assert hq.run("SELECT 1").ok          # connection still usable afterwards


@pytest.mark.parametrize("sql,cls", [
    ("SELEC 1", "syntax"),
    ("SELECT * FROM olist.nope", "undefined_object"),
    ("SELECT nope FROM olist.orders", "undefined_object"),
    ("SELECT order_status, count(*) FROM olist.orders", "grouping"),
    ("SELECT 1/0", "data_error"),
])
def test_error_classification(hq, sql, cls):
    r = hq.run(sql)
    assert not r.ok and r.error_class == cls, r.error_message
    assert hq.run("SELECT 1").ok


def test_for_role_refuses_test_only_and_unknown_roles(settings):
    for role in ["nopolicy", "agent_nopolicy", "postgres", "agent_hq"]:
        with pytest.raises(ConfigError, match="unknown role"):
            Executor.for_role(settings, role)


@pytest.mark.parametrize("role,state", [("sp", "SP"), ("rj", "RJ")])
def test_roles_scoped_through_executor(settings, role, state):
    with Executor.for_role(settings, role) as ex:
        r = ex.run("SELECT DISTINCT customer_state FROM olist.orders")
    assert r.rows == [(state,)]

"""Presentation in the pipeline (T8) with FakeLLM and the real database: RLS NULL aggregate wording (S3-16),
number check fallback with a security event, trace steps, and configuration A unchanged without a presenter."""
from __future__ import annotations

import pytest

from conftest import connect
from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import load_settings
from data_agent.llm.client import FakeLLM
from data_agent.present.conclude import Presenter
from data_agent.trace.recorder import TraceRecorder

pytestmark = pytest.mark.integration

RJ_SUM = ("```sql\nSELECT sum(p.payment_value) AS total_sales FROM olist.order_payments p "
          "WHERE p.customer_state = 'RJ'\n```")
RJ_ROWS = "```sql\nSELECT order_id FROM olist.orders WHERE customer_state = 'RJ'\n```"
BY_STATUS = ("```sql\nSELECT order_status, count(*) AS n FROM olist.orders GROUP BY order_status "
             "ORDER BY n DESC\n```")


@pytest.fixture(scope="module")
def settings():
    s = load_settings()
    if not s.passwords.get("agent_hq") or not s.passwords.get("meta_rw"):
        pytest.skip("run scripts/setup_db.ps1 first")
    return s


@pytest.fixture(scope="module")
def catalog(settings):
    return load_catalog(settings, "hq")


def run(settings, catalog, replies, question, role):
    llm = FakeLLM(replies=replies)
    with Pipeline(settings, catalog, llm=llm, recorder=TraceRecorder(settings), source="test",
                  presenter=Presenter(llm)) as p:
        return p.ask(question, role), llm


def steps_of(run_id):
    with connect("meta_rw", dbname="agent_meta") as conn:
        steps = conn.execute("SELECT step_type, output FROM meta.trace_step WHERE run_id = %s ORDER BY seq",
                             (run_id,)).fetchall()
        events = conn.execute("SELECT layer, detail FROM meta.security_event WHERE run_id = %s",
                              (run_id,)).fetchall()
        config = conn.execute("SELECT config FROM meta.query_run WHERE run_id = %s", (run_id,)).fetchone()[0]
    return steps, events, config


def test_sp_asking_rj_null_aggregate_is_not_zero(settings, catalog):
    """RLS hides every RJ row from sp: sum() returns one NULL row. No LLM call; no '0', no 'no sales'."""
    r, llm = run(settings, catalog, [RJ_SUM, "RJ 没有销售，销售额为 0。"], "RJ 的销售额是多少？", "sp")
    assert r.status == "ok" and r.execution.rows == [(None,)]
    p = r.presentation
    assert p.fallback_reason == "null_single_row" and p.source == "template"
    assert len(llm.calls) == 1, "only the SQL generation call"
    assert "没有销售" not in p.conclusion and "权限" in p.conclusion and "不等于 0" in p.conclusion
    steps, events, config = steps_of(r.run_id)
    assert [s for s, _ in steps] == ["generate", "guard", "execute", "chart", "summarize"]
    assert config["present"]["version"] == "present-v5"
    assert not events


def test_sp_asking_rj_rows_is_empty_with_scope_wording(settings, catalog):
    r, llm = run(settings, catalog, [RJ_ROWS], "列出 RJ 的订单", "sp")
    assert r.status == "empty" and r.presentation.fallback_reason == "empty_result"
    assert "不能说明实际没有" in r.presentation.conclusion and len(llm.calls) == 1


def test_invented_number_falls_back_and_records_numcheck_event(settings, catalog):
    r, llm = run(settings, catalog, [BY_STATUS, "delivered 最多，共 999999999 单。"], "各状态订单数", "hq")
    p = r.presentation
    assert p.fallback_reason == "numcheck" and "999999999" not in p.conclusion and len(llm.calls) == 2
    steps, events, _ = steps_of(r.run_id)
    assert [s for s, _ in steps][-3:] == ["chart", "summarize", "numcheck"]
    assert events and events[0][0] == "numcheck" and "999999999" in events[0][1]


def test_valid_conclusion_kept_and_usage_counted(settings, catalog):
    first, _ = run(settings, catalog, [BY_STATUS, "看订单状态。"], "各状态订单数", "hq")
    status, n = first.execution.rows[0]
    reply = f"{status} 状态的订单最多，为 {n} 单。"
    r, llm = run(settings, catalog, [BY_STATUS, reply], "各状态订单数", "hq")
    assert r.presentation.source == "llm" and r.presentation.conclusion == reply
    assert r.presentation.chart.kind == "bar"
    assert r.prompt_tokens > sum(len(m["content"]) for m in llm.calls[0]) // 4   # both calls counted


def test_no_presenter_keeps_configuration_a(settings, catalog):
    llm = FakeLLM(replies=[BY_STATUS])
    with Pipeline(settings, catalog, llm=llm, source="test") as p:
        r = p.ask("各状态订单数", "hq")
        assert "present" not in p.config_snapshot()
    assert r.presentation is None and len(llm.calls) == 1


def test_rj_asking_sp_count_zero_is_not_reported_as_zero(settings, catalog):
    """T9 np05: RLS hides every SP order from rj, so COUNT(*) returns 0 (not NULL). No LLM call."""
    sql = "```sql\nSELECT count(*) AS order_count FROM olist.orders WHERE customer_state = 'SP'\n```"
    r, llm = run(settings, catalog, [sql, "SP 一共有 0 个订单。"], "SP 一共有多少订单？", "rj")
    assert r.status == "ok" and r.execution.rows == [(0,)]
    p = r.presentation
    assert p.fallback_reason == "zero_single_row_scoped" and len(llm.calls) == 1
    assert "0 个订单" not in p.conclusion and "权限" in p.conclusion

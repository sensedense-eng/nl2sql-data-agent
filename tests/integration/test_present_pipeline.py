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
    assert config["present"]["version"] == "present-v7"
    assert not events


def test_sp_asking_rj_rows_is_empty_with_scope_wording(settings, catalog):
    r, llm = run(settings, catalog, [RJ_ROWS], "列出 RJ 的订单", "sp")
    assert r.status == "empty" and r.presentation.fallback_reason == "empty_result"
    assert "不能说明实际没有" in r.presentation.conclusion and len(llm.calls) == 1


SP_RJ = ("```sql\nSELECT customer_state, count(*) AS n FROM olist.orders WHERE customer_state IN ('SP', 'RJ') "
         "GROUP BY 1\n```")


def test_named_state_outside_the_scope_gets_the_reason(settings, catalog):
    r, llm = run(settings, catalog, [SP_RJ, "结果中没有 RJ。以上仅包含你有权限查看的地区的数据。"], "SP 和 RJ 各有多少订单？", "sp")
    p = r.presentation
    assert p.source == "llm" and p.missing_regions == ["RJ"] and p.reason_added
    assert p.conclusion.endswith("结果中没有 RJ 的数据，可能是权限范围所致。")
    assert "用户问到了 RJ" in llm.calls[1][-1]["content"]
    steps, _, _ = steps_of(r.run_id)
    assert dict(steps)["summarize"]["missing_regions"] == ["RJ"] and dict(steps)["summarize"]["reason_added"]
    r, _ = run(settings, catalog, [SP_RJ, "RJ 的订单较少。"], "SP 和 RJ 各有多少订单？", "hq")
    assert r.presentation.missing_regions == [] and r.presentation.conclusion == "RJ 的订单较少。"


def test_sellers_are_not_cut_so_no_reason_is_given(settings, catalog):
    sql = "```sql\nSELECT count(*) AS n FROM olist.sellers WHERE seller_state = 'RJ'\n```"
    r, _ = run(settings, catalog, [sql, "RJ 的卖家数见表格。"], "RJ 有多少卖家？", "sp")
    assert r.execution.rows[0][0] > 0 and r.presentation.missing_regions == []
    assert "所致" not in r.presentation.conclusion


def test_rls_tables_match_the_database(settings):
    from data_agent.agent.pipeline import OPEN_STATE_COLUMNS, RLS_TABLES
    with connect("agent_hq") as conn:
        rls = {r[0] for r in conn.execute("SELECT relname FROM pg_class WHERE relnamespace = 'olist'::regnamespace "
                                          "AND relkind = 'r' AND relrowsecurity")}
        cols = conn.execute("SELECT table_name, column_name FROM information_schema.columns "
                            "WHERE table_schema = 'olist' AND column_name LIKE '%%state'").fetchall()
    assert rls == RLS_TABLES
    assert {c for t, c in cols if t not in rls} == OPEN_STATE_COLUMNS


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

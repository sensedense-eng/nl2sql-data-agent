"""agent.repair: the intent check, SQL comparison and feedback text (no database, no LLM)."""
from __future__ import annotations

from data_agent.agent import repair as rp


def test_kept_literals_only_column_equals_literal_in_where():
    sql = ("SELECT state, count(*) FROM olist.customers c WHERE c.customer_state = 'RJ' AND 2017 = year "
           "AND price > 10 AND city LIKE 'rio%' GROUP BY state HAVING count(*) = 5")
    assert rp.kept_literals(sql) == {"rj", "2017"}


def test_kept_literals_in_subquery_where():
    sql = "SELECT * FROM t WHERE id IN (SELECT id FROM u WHERE kind = 'x')"
    assert rp.kept_literals(sql) == {"x"}


def test_missing_when_filter_dropped():
    prev = "SELECT sum(p) FROM olist.orders WHERE customer_state = 'RJ' AND y = 2017"
    assert rp.missing_conditions(prev, "SELECT sum(p) FROM olist.orders WHERE y = 2017") == ["rj"]
    assert rp.missing_conditions(prev, "SELECT sum(p) FROM olist.orders") == ["2017", "rj"]


def test_loosening_to_like_is_missing():
    prev = "SELECT * FROM t WHERE state = 'RJ'"
    assert rp.missing_conditions(prev, "SELECT * FROM t WHERE state LIKE '%RJ%'") == ["rj"]


def test_case_fix_rename_and_in_list_are_kept():
    prev = "SELECT * FROM t WHERE status = 'Delivered' AND bad_col = 'SP'"
    assert rp.missing_conditions(prev, "SELECT * FROM t WHERE status = 'delivered' AND state IN ('SP', 'RJ')") == []


def test_unparsable_previous_sql_keeps_nothing():
    assert rp.missing_conditions("SELEC broken (", "SELECT 1") == []


def test_negative_numbers():
    assert rp.kept_literals("SELECT * FROM t WHERE x = -3") == {"-3"}
    assert rp.missing_conditions("SELECT * FROM t WHERE x = -3", "SELECT * FROM t WHERE x = 3") == ["-3"]


def test_same_sql_ignores_layout_and_keyword_case():
    assert rp.same_sql("select a from t where b = 1", "SELECT a\n  FROM t\n WHERE b = 1")
    assert not rp.same_sql("SELECT a FROM t WHERE b = 1", "SELECT a FROM t WHERE b = 2")


def test_feedback_truncates_and_does_not_expand_dollars():
    text = rp.feedback("E: $error.", "error", "x" * 600 + " $schema")
    assert text == "E: " + "x" * 500 + "."
    assert rp.feedback("E: $error", "error", "cost $1 $schema") == "E: cost $1 $schema"


def test_continue_messages_appends_previous_sql_and_feedback():
    base = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    out = rp.continue_messages(base, "SELECT 1", "fix it")
    assert out[:2] == base and out[2] == {"role": "assistant", "content": "```sql\nSELECT 1\n```"}
    assert out[3] == {"role": "user", "content": "fix it"} and len(base) == 2

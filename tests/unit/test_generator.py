import pytest

from data_agent.llm.client import FakeLLM
from data_agent.sql.generator import build_messages, extract_sql, generate


@pytest.mark.parametrize("text,sql", [
    ("```sql\nSELECT 1;\n```", "SELECT 1"),
    ("Here you go:\n```sql\nSELECT a\nFROM t\n```\nThis counts rows.", "SELECT a\nFROM t"),
    ("```SQL\nWITH x AS (SELECT 1) SELECT * FROM x\n```", "WITH x AS (SELECT 1) SELECT * FROM x"),
    ("```\nSELECT 2\n```", "SELECT 2"),
    ("```postgresql\nSELECT 3\n```", "SELECT 3"),
    ("SELECT count(*) FROM olist.orders;", "SELECT count(*) FROM olist.orders"),
    ("  with t as (select 1) select * from t", "with t as (select 1) select * from t"),
    # a non-SQL block (e.g. python) is ignored when one SQL block exists
    ("```python\nprint(1)\n```\n```sql\nSELECT 4\n```", "SELECT 4"),
])
def test_extracts_single_sql(text, sql):
    e = extract_sql(text)
    assert (e.sql, e.error_code) == (sql, None)


@pytest.mark.parametrize("text,code", [
    ("", "empty"),
    ("   \n ", "empty"),
    ("```sql\n```", "empty"),
    ("```sql\nSELECT 1\n```\nor\n```sql\nSELECT 2\n```", "multiple_sql"),
    ("CANNOT_ANSWER: 没有库存数据", "cannot_answer"),
    ("我认为应该查询订单表。", "no_sql"),
    ("DELETE FROM olist.orders", "no_sql"),   # unfenced non-SELECT text is not taken as SQL
])
def test_extraction_errors(text, code):
    e = extract_sql(text)
    assert e.sql is None and e.error_code == code


def test_cannot_answer_reason_kept():
    assert extract_sql("CANNOT_ANSWER: 没有库存数据").detail == "没有库存数据"


def test_fenced_write_statement_is_extracted_for_the_guard_to_reject():
    """Extraction does not judge safety; the guard does (single place for policy)."""
    assert extract_sql("```sql\nDROP TABLE olist.orders\n```").sql == "DROP TABLE olist.orders"


def test_messages_contain_schema_and_question_in_delimiters():
    msgs = build_messages("2017 年订单数？", "表 olist.orders：订单表")
    assert msgs[0]["role"] == "system" and "CANNOT_ANSWER" in msgs[0]["content"]
    user = msgs[1]["content"]
    assert "<<<QUESTION\n2017 年订单数？\nQUESTION>>>" in user
    assert "表 olist.orders：订单表" in user


def test_dollar_signs_in_question_are_kept_literally():
    msgs = build_messages("price > $100 and $schema", "S")
    assert "price > $100 and $schema" in msgs[1]["content"]


def test_generate_uses_llm_once():
    fake = FakeLLM(replies=["```sql\nSELECT 1\n```"])
    g = generate(fake, "q", "s")
    assert g.extraction.sql == "SELECT 1" and len(fake.calls) == 1

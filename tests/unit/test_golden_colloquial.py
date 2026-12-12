"""Colloquial golden set (F3) and the glossary: same answers as the signed explicit set, no metric in the question."""
from __future__ import annotations

import re

import pytest
import yaml

from data_agent.evaluation.golden import COLLOQUIAL_PATH, SIGNED_PATH, load_items
from data_agent.evaluation.lenient import has_order_by
from data_agent.schema.glossary import DEFAULT_GLOSSARY, NO_SQL, load_glossary
from data_agent.sql import generator
from data_agent.sql.guard import check
from golden_items import POLICY

ITEMS = load_items(path=COLLOQUIAL_PATH)[0]
SIGNED = {it["id"]: it for it in load_items(path=SIGNED_PATH)[0]}
GLOSSARY = yaml.safe_load(DEFAULT_GLOSSARY.read_text(encoding="utf-8"))


def test_set_is_signed_and_covers_the_six_traps():
    raw = yaml.safe_load(COLLOQUIAL_PATH.read_text(encoding="utf-8"))["items"]
    assert len(ITEMS) == len(raw) == 15                       # load_items drops unsigned items
    assert {it["based_on"] for it in ITEMS if it.get("trap")} == {i for i, it in SIGNED.items() if it.get("trap")}


@pytest.mark.parametrize("item", ITEMS, ids=lambda it: it["id"])
def test_item_equals_its_signed_explicit_version(item):
    base = SIGNED[item["based_on"]]
    for key in ("gold_sql", "naive_sql", "role", "trap"):
        assert item.get(key) == base.get(key), key


@pytest.mark.parametrize("item", ITEMS, ids=lambda it: it["id"])
def test_question_states_no_metric(item):
    assert "口径" not in item["question"] and not re.search(r"[a-z_]{3,}", item["question"])


@pytest.mark.parametrize("item", ITEMS, ids=lambda it: it["id"])
def test_gold_passes_the_guard_and_glossary_covers_the_item(item):
    assert check(item["gold_sql"], POLICY).ok
    assert set(item["glossary_terms"]) <= {t["term"] for t in GLOSSARY["terms"]}


def test_row_order_counts_only_when_the_question_asks_for_a_ranking():
    marked = {it["id"] for it in ITEMS if it.get("order_matters")}
    assert marked == {it["id"] for it in ITEMS if re.search(r"最.{1,2}的? ?\d+ 个", it["question"])}
    assert marked == {"f3_top10_categories", "f3_top5_sellers", "f3_rj_top10_cities"}
    # the first rule: every multi-row gold has an ORDER BY
    assert {it["id"] for it in ITEMS if not has_order_by(it["gold_sql"])} == {
        "f3_orders_with_review", "f3_repeat_customers", "f3_delivery_days", "f3_sp_avg_ticket"}


def test_glossary_terms_come_from_signed_items():
    assert all(t["source"] in SIGNED for t in GLOSSARY["terms"])


def test_text_only_block_is_the_full_block_without_the_sql_lines():
    full, text = load_glossary(), load_glossary(with_sql=False)
    lines = [x for x in full.block().split("\n") if not x.startswith("  SQL 写法：")]
    assert "\n".join(lines) == text.block()
    assert full.block().count("  SQL 写法：") == sum(t["sql"] != NO_SQL for t in GLOSSARY["terms"])
    assert full.config()["sha256"] == text.config()["sha256"] and full.config() != text.config()


def test_glossary_goes_between_schema_and_question_and_keeps_the_prefix():
    a = generator.build_messages("问题甲", "SCHEMA_TEXT")[1]["content"]
    g = generator.build_messages("问题甲", "SCHEMA_TEXT", hints=load_glossary().block())[1]["content"]
    head = a[:a.index("用户问题")]
    assert g.startswith(head) and g.endswith(a[a.index("用户问题"):])
    assert g.index("SCHEMA>>>") < g.index("业务术语表") < g.index("问题甲")

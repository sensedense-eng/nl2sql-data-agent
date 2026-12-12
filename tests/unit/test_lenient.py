"""Lenient comparison (main metric of the colloquial golden set): what it forgives and what it does not."""
import datetime as dt
from decimal import Decimal as D

import pytest

from data_agent.evaluation import lenient as ln
from data_agent.evaluation.golden import compare
from data_agent.evaluation.lenient import diagnose, has_order_by, lenient_match, score


def same(gold, pred, columns=None, ordered=True):
    return lenient_match(gold, pred, columns or [f"c{i}" for i in range(len(gold[0]))], ordered=ordered)


# ------------------------------------------------------------------------------------------------ numbers
def test_numbers_are_rounded_to_the_gold_column():
    assert same([(D("12.09"),)], [(D("12.0940123"),)])
    assert same([(D("12.09"),)], [(12.0940123,)])
    assert not same([(D("12.09"),)], [(D("12.10"),)])
    assert not same([(D("12.09"),)], [(D("12"),)])


def test_rounding_is_half_up_like_postgres():
    assert same([(D("0.13"),)], [(D("0.125"),)])
    assert same([(D("-0.13"),)], [(D("-0.125"),)])


def test_precision_is_the_columns_not_the_single_values():
    # float 4.1 next to 4.09: the column has 2 decimals, so 4.14 is not 4.1
    assert not same([(4.09,), (4.1,)], [(4.09,), (4.14,)])
    assert same([(D("12.50"),)], [(D("12.501"),)])


def test_integer_types_do_not_matter_but_values_do():
    assert same([(5,)], [(D("5.00"),)])
    assert not same([(5,)], [(6,)])


def test_null_only_equals_null():
    assert same([(None, 1)], [(None, 1)])
    assert not same([(0, 1)], [(None, 1)])


def test_number_never_equals_text_or_boolean():
    assert not same([(1,)], [("1",)])
    assert not same([(1,)], [(True,)])
    assert not same([(True,)], [(1,)])


# ---------------------------------------------------------------------------------------- dates and periods
@pytest.mark.parametrize("pred", [
    ["2017-01", "2017-02"], ["2017-1", "2017-2"], ["2017/01", "2017/02"], ["2017年1月", "2017年02月"],
    ["201701", "201702"], [201701, 201702], [1, 2], [D("1"), D("2")], ["2017-01-01", "2017-02-01"],
    [dt.date(2017, 1, 1), dt.date(2017, 2, 1)], [dt.datetime(2017, 1, 1), dt.datetime(2017, 2, 1)],
    ["2017-01-01 00:00:00", "2017-02-01 00:00:00"]])
def test_month_spellings(pred):
    assert same([("2017-01", 10), ("2017-02", 20)], list(zip(pred, [10, 20])))


@pytest.mark.parametrize("pred", [
    ["2017-01", "2017-03"], [dt.date(2017, 1, 2), dt.date(2017, 2, 1)], ["2018-01", "2018-02"], [0, 1],
    ["2017-13", "2017-02"], ["一月", "二月"]])
def test_wrong_or_unreadable_months(pred):
    assert not same([("2017-01", 10), ("2017-02", 20)], list(zip(pred, [10, 20])))


def test_bare_month_number_needs_a_single_gold_year():
    assert not same([("2017-12",), ("2018-01",)], [(12,), (1,)])


@pytest.mark.parametrize("pred", [[1, 2], [D("1"), 2.0], ["Q1", "q2"], ["2018-Q1", "2018-Q2"], ["2018Q1", "2018 Q2"],
                                  ["第1季度", "第2季度"], ["2018年1季度", "2018年第2季度"],
                                  [dt.datetime(2018, 1, 1), dt.datetime(2018, 4, 1)]])
def test_quarter_spellings(pred):
    assert same([(1, 10), (2, 20)], list(zip(pred, [10, 20])), ["quarter", "n"])


@pytest.mark.parametrize("pred", [["2017-Q1", "2018-Q2"], [2, 3], [dt.date(2018, 2, 1), dt.date(2018, 4, 1)]])
def test_wrong_quarters(pred):
    assert not same([(1, 10), (2, 20)], list(zip(pred, [10, 20])), ["quarter", "n"])


def test_quarter_reading_needs_a_quarter_column():
    assert not same([(1, 10), (2, 20)], [("Q1", 10), ("Q2", 20)], ["review_score", "n"])


def test_date_equals_midnight_timestamp_only():
    g = [(dt.date(2018, 5, 1),)]
    assert same(g, [(dt.datetime(2018, 5, 1),)]) and same(g, [("2018-05-01",)])
    assert not same(g, [(dt.datetime(2018, 5, 1, 12),)])


# ---------------------------------------------------------------------------------------- columns and rows
def test_columns_in_any_order_matched_by_value():
    gold = [("SP", 10, D("0.5000")), ("RJ", 5, D("0.2500"))]
    assert same(gold, [(0.5, "SP", 10), (0.25, "RJ", 5)])
    assert not same(gold, [("SP", 10), ("RJ", 5)])
    assert not same(gold, [("SP", 10, 0.5, 1), ("RJ", 5, 0.25, 1)])


def test_column_matching_keeps_rows_together():
    # each column agrees on its own, the rows do not
    assert not same([("a", 1), ("b", 2)], [("a", 2), ("b", 1)], ordered=False)
    # two columns with equal value sets: only one of the assignments fits the rows
    assert same([(1, 2, "x"), (2, 1, "y")], [(2, 1, "x"), (1, 2, "y")], ordered=False)


def test_same_column_cannot_serve_twice():
    assert not same([(1, 1)], [(1, 2)])


def test_row_order_and_duplicates():
    gold = [(1, "a"), (2, "b")]
    assert same(gold, gold[::-1], ordered=False) and not same(gold, gold[::-1], ordered=True)
    assert not same([(1,), (1,)], [(1,)], ordered=False)
    assert not same([(1,), (1,), (2,)], [(1,), (2,), (2,)], ordered=False)


def test_empty_results():
    assert lenient_match([], [], ["a"], ordered=True)
    assert not lenient_match([], [(1,)], ["a"], ordered=True)


def test_only_the_outermost_order_by_counts():
    assert has_order_by("SELECT a FROM t ORDER BY a LIMIT 5")
    assert has_order_by("WITH x AS (SELECT 1 AS a) SELECT a FROM x ORDER BY 1")
    assert not has_order_by("SELECT count(*) OVER (ORDER BY a) FROM t")
    assert not has_order_by("SELECT count(*) FROM (SELECT a FROM t ORDER BY a LIMIT 5) x")


# -------------------------------------------------------------------------------------------- diagnosis
def why(gold, pred, columns=None, ordered=True):
    return diagnose(gold, pred, columns or [f"c{i}" for i in range(len(gold[0]))], ordered=ordered)


def test_diagnosis_names_the_smallest_relaxation():
    gold = [("a", D("0.5776")), ("b", D("0.1234"))]
    assert why(gold, gold[::-1]) == (ln.ROW_ORDER,)
    assert why(gold, [("a", 1, 0.5776), ("b", 2, 0.1234)]) == (ln.EXTRA_COLUMNS,)
    assert why(gold, [("a",), ("b",)]) == (ln.MISSING_COLUMNS,)
    assert why(gold, [("a", D("57.76")), ("b", D("12.34"))]) == (ln.PERCENT,)
    assert why(gold, [("a", D("0.58")), ("b", D("0.12"))]) == (ln.COARSER,)
    assert why(gold, [("a", D("57.8")), ("b", D("12.3"))]) == (ln.PERCENT, ln.COARSER)
    assert why([(False, 9), (True, 3)], [("准时", 9), ("延误", 3)]) == (ln.LABELS,)


def test_diagnosis_does_not_excuse_wrong_values():
    gold = [("a", D("0.5776")), ("b", D("0.1234"))]
    assert why(gold, [("a", D("0.5775")), ("b", D("0.1234"))]) is None
    assert why(gold, [("a", 1), ("b", 0)]) is None            # rounded away completely
    assert why([(99441,)], [(99224,)]) is None


def test_score_labels():
    q = "SELECT a, b FROM t ORDER BY a"
    gold = [("a", D("1.25")), ("b", D("2.50"))]

    def label(pred):
        return score(gold, pred, ["a", "b"], q, order_matters=True, strict=compare(gold, pred).ex_set).as_dict()

    assert label(gold) == {"lenient": True, "error_type": "right", "why": [], "lenient_gold_order": True}
    assert label([(D("1.2468"), "a"), (D("2.5"), "b")])["error_type"] == "format"
    # strict EX ignores row order, the lenient metric does not when the question asks for a ranking
    assert label(gold[::-1]) == {"lenient": False, "error_type": "output_form", "why": ["row_order"],
                                 "lenient_gold_order": False}
    assert label([("a", 1), ("b", 2)])["error_type"] == "logic"


def test_row_order_is_free_when_the_question_does_not_ask_for_one():
    """The first rule (order counts whenever gold has ORDER BY) stays visible as lenient_gold_order."""
    gold = [("a", 2), ("b", 1)]
    q = "SELECT a, b FROM t ORDER BY b DESC"
    d = score(gold, gold[::-1], ["a", "b"], q, order_matters=False, strict=True).as_dict()
    assert d == {"lenient": True, "error_type": "right", "why": [], "lenient_gold_order": False}
    assert not score(gold, [("a", 1), ("b", 2)], ["a", "b"], q, order_matters=False, strict=False).correct

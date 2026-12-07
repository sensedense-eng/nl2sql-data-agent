import datetime as dt
from decimal import Decimal

from data_agent.present.chart import choose_chart, column_kind


def test_no_rows_no_chart():
    assert choose_chart(["n"], []).kind == "none"


def test_single_value_is_number():
    s = choose_chart(["total"], [(Decimal("123.40"),)])
    assert s.kind == "number" and s.y == ["total"]


def test_single_text_value_is_table():
    assert choose_chart(["city"], [("sao paulo",)]).kind == "table"


def test_single_row_several_columns_is_table():
    assert choose_chart(["a", "b"], [(1, 2)]).kind == "table"


def test_time_series_text_month_is_line():
    s = choose_chart(["month", "orders"], [("2017-01", 10), ("2017-02", 12)])
    assert (s.kind, s.x, s.y) == ("line", "month", ["orders"])


def test_time_series_date_values_is_line():
    s = choose_chart(["d", "n"], [(dt.date(2017, 1, 1), 1), (dt.date(2017, 1, 2), 2)])
    assert s.kind == "line" and s.x == "d"


def test_integer_year_column_by_name_is_time():
    assert column_kind("order_year", [2016, 2017]) == "time"
    assert column_kind("订单年份", [2016, 2017]) == "time"
    s = choose_chart(["year", "revenue"], [(2016, 1.5), (2017, 2.5)])
    assert s.kind == "line" and s.x == "year" and s.y == ["revenue"]


def test_integer_column_without_time_name_is_number():
    assert column_kind("n_items", [2016, 2017]) == "number"


def test_category_and_number_is_bar():
    s = choose_chart(["state", "orders"], [("SP", 5), ("RJ", 3), ("MG", 2)])
    assert (s.kind, s.x, s.y) == ("bar", "state", ["orders"])


def test_too_many_categories_is_table():
    rows = [(f"c{i}", i) for i in range(31)]
    assert choose_chart(["cat", "n"], rows).kind == "table"


def test_text_only_is_table():
    assert choose_chart(["a", "b"], [("x", "y"), ("z", "w")]).kind == "table"


def test_nulls_ignored_for_typing_and_bool_not_number():
    assert column_kind("x", [None, 1, None]) == "number"
    assert column_kind("x", [None, None]) == "empty"
    assert column_kind("flag", [True, False]) == "text"


def test_at_most_three_series():
    s = choose_chart(["m", "a", "b", "c", "d"], [("2017-01", 1, 2, 3, 4), ("2017-02", 1, 2, 3, 4)])
    assert s.kind == "line" and s.y == ["a", "b", "c"]

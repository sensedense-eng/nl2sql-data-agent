import datetime as dt
from decimal import Decimal

from data_agent.evaluation.golden import compare


def test_types_normalised_but_values_strict():
    gold = [("SP", 41746, Decimal("12.56"), dt.date(2017, 1, 1))]
    assert compare(gold, [("SP", 41746.0, 12.56, dt.date(2017, 1, 1))]) == (True, True)
    assert compare(gold, [("SP", 41746, Decimal("12.5634"), dt.date(2017, 1, 1))]) == (False, False)  # rounding rule


def test_order_insensitive_ex_and_ordered_variant():
    gold = [(1, "a"), (2, "b")]
    assert compare(gold, [(2, "b"), (1, "a")]) == (True, False)


def test_multiset_not_set_and_column_order_matters():
    assert compare([(1,), (1,)], [(1,)]) == (False, False)
    assert compare([(1, "a")], [("a", 1)]) == (False, False)


def test_bool_not_confused_with_number():
    assert compare([(True, 3)], [(1, 3)]) == (False, False)

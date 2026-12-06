import datetime as dt
from decimal import Decimal

from data_agent.evaluation.golden import Match, compare


def test_types_normalised_but_values_strict():
    gold = [("SP", 41746, Decimal("12.56"), dt.date(2017, 1, 1))]
    assert compare(gold, [("SP", 41746.0, 12.56, dt.date(2017, 1, 1))]) == Match(True, True, True)
    assert compare(gold, [("SP", 41746, Decimal("12.5634"), dt.date(2017, 1, 1))]) == Match(False, False, False)


def test_row_order_only_affects_ex_ordered():
    gold = [(1, "a"), (2, "b")]
    assert compare(gold, [(2, "b"), (1, "a")]) == Match(True, True, False)


def test_duplicate_counts_split_set_from_multiset():
    # BIRD's official EX compares sets: a missing duplicate still counts as correct there
    assert compare([(1,), (1,)], [(1,)]) == Match(True, False, False)
    assert compare([(1,), (2,)], [(1,), (2,), (2,)]) == Match(True, False, False)


def test_column_order_matters_at_every_level():
    assert compare([(1, "a")], [("a", 1)]) == Match(False, False, False)


def test_bool_not_confused_with_number():
    assert compare([(True, 3)], [(1, 3)]) == Match(False, False, False)


def test_levels_are_nested():
    cases = [([(1,), (1,), (2,)], p) for p in ([(2,), (1,), (1,)], [(1,), (2,)], [(1,), (1,), (2,)], [(3,)])]
    for gold, pred in cases:
        m = compare(gold, pred)
        assert (not m.ex_ordered or m.ex_multiset) and (not m.ex_multiset or m.ex_set)

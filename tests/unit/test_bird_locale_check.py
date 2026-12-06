"""Rewrites used by scripts/bird_locale_check.py: COLLATE "und-x-icu" on case-folding arguments and on
ORDER BY keys; everything else unchanged."""
from __future__ import annotations

from bird_locale_check import rewrite_case, rewrite_order


def test_case_folding_arguments_get_icu_collation():
    sql = "SELECT COUNT(*) FROM t WHERE LOWER(name) = 'école' AND city ILIKE '%são%' AND UPPER(code) = 'X'"
    out = rewrite_case(sql)
    assert 'LOWER(name COLLATE "und-x-icu")' in out
    assert 'UPPER(code COLLATE "und-x-icu")' in out
    assert 'city COLLATE "und-x-icu" ILIKE' in out
    assert rewrite_case("SELECT a FROM t WHERE a = 'x'") is None


def test_order_keys_rewritten_only_where_kept():
    sql = "SELECT name, n FROM t ORDER BY name DESC, n LIMIT 1"
    assert rewrite_order(sql, {0}).endswith('ORDER BY name COLLATE "und-x-icu" DESC, n LIMIT 1')
    assert rewrite_order(sql, set()).endswith("ORDER BY name DESC, n LIMIT 1")

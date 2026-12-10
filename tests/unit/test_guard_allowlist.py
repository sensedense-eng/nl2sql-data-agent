"""Decision S3-9: every name on the G08 name allowlist must actually pass G08, whatever class sqlglot parses
it to; regexp_split_to_table (and only it) may be a FROM item."""
from __future__ import annotations

import pytest
import sqlglot
from sqlglot import exp

from data_agent.sql import guard
from data_agent.sql.guard import REPAIRABLE, SECURITY, GuardPolicy, check

P = GuardPolicy(allowed_schema="olist", allowed_tables=frozenset({"orders", "customers"}))

# A call that parses for each name; names not listed are tried as name(x).
CALLS = {
    "date_part": "date_part('year', x)", "to_char": "to_char(x, 'YYYY')", "to_date": "to_date(x, 'YYYY')",
    "to_timestamp": "to_timestamp(x, 'YYYY')", "make_date": "make_date(2020, 1, 1)",
    "rank": "rank() OVER (ORDER BY x)", "dense_rank": "dense_rank() OVER (ORDER BY x)",
    "percent_rank": "percent_rank() OVER (ORDER BY x)", "cume_dist": "cume_dist() OVER (ORDER BY x)",
    "ntile": "ntile(4) OVER (ORDER BY x)", "translate": "translate(x, 'a', 'b')",
    "regexp_replace": "regexp_replace(x, 'a', 'b')", "width_bucket": "width_bucket(x, 0, 10, 5)",
    "div": "div(x, 2)", "date_bin": "date_bin('1 day', x, x)", "array_length": "array_length(x, 1)",
    "string_to_array": "string_to_array(x, ',')", "regexp_split_to_table": "regexp_split_to_table(x, ',')",
    "chr": "chr(10)",
}


def _keys(sql: str) -> list[tuple[str, str]]:
    tree = sqlglot.parse_one(sql, read="postgres")
    return [guard._func_key(f) for f in tree.find_all(exp.Func)]


@pytest.mark.parametrize("name", sorted(guard.ALLOWED_ANON_FUNCS))
def test_allowlisted_name_is_not_rejected_by_its_parsed_class(name):
    """A name on ALLOWED_ANON_FUNCS that sqlglot parses to a class missing from ALLOWED_FUNC_CLASSES is
    'on the list but rejected' (Q3-7, translate). Every function node of the call must be allowed."""
    call = CALLS.get(name, f"{name}(x)")
    for kind, key in _keys(f"SELECT {call}"):
        allowed = guard.ALLOWED_ANON_FUNCS if kind == "anon" else guard.ALLOWED_FUNC_CLASSES
        assert key in allowed, f"{name}() parses to {kind} {key}, which G08 rejects"
    r = check(f"SELECT {call} FROM olist.orders", P)
    assert r.ok, (name, r.rule_id, r.message)


def test_allowed_from_funcs_are_allowlisted_names():
    assert guard.ALLOWED_FROM_FUNCS <= guard.ALLOWED_ANON_FUNCS


def test_translate_allowed_and_regenerated():
    r = check("SELECT translate(customer_city, 'ã', 'a') FROM olist.customers", P)
    assert r.ok, (r.rule_id, r.message)
    assert "TRANSLATE(customer_city" in r.sql


@pytest.mark.parametrize("sql", [
    "SELECT dx FROM olist.customers AS c, regexp_split_to_table(c.customer_city, ' ') AS parts(dx)",
    "SELECT w, count(*) FROM regexp_split_to_table('a b a', ' ') AS w GROUP BY w",
    "SELECT w FROM olist.customers AS c JOIN regexp_split_to_table(c.customer_city, ' ') AS w ON TRUE",
])
def test_regexp_split_to_table_in_from_allowed(sql):
    r = check(sql, P)
    assert r.ok, (r.rule_id, r.message)
    assert "REGEXP_SPLIT_TO_TABLE(" in r.sql


@pytest.mark.parametrize("sql,rule,category", [
    # other table functions in FROM stay out
    ("SELECT x FROM regexp_matches('a', 'a') AS x", "G07", SECURITY),
    ("SELECT x FROM generate_series(1, 3) AS x", "G07", SECURITY),
    ("SELECT x FROM pg_ls_dir('.') AS x", "G07", SECURITY),
    # schema-qualified call
    ("SELECT x FROM pg_catalog.regexp_split_to_table('a', ',') AS x", "G07", SECURITY),
    # the arguments are still checked
    ("SELECT x FROM regexp_split_to_table((SELECT rolname FROM pg_roles LIMIT 1), ',') AS x", "G07", SECURITY),
    ("SELECT x FROM regexp_split_to_table(current_setting('data_directory'), '/') AS x", "G08", SECURITY),
    ("SELECT x FROM regexp_split_to_table(array_to_string(regexp_match('a', 'a'), ','), ',') AS x",
     "G08", REPAIRABLE),
])
def test_from_position_still_rejected(sql, rule, category):
    r = check(sql, P)
    assert not r.ok
    assert (r.rule_id, r.category) == (rule, category), r.message


@pytest.mark.parametrize("sql", ["TRUNCATE orders", "TRUNCATE TABLE orders", "TRUNCATE olist.orders",
                                 "TRUNCATE TABLE olist.orders CASCADE"])
def test_truncate_statement_rejected_g04(sql):
    """Allowing the Trunc class (S3-9) must not touch the TRUNCATE statement (sqlglot TruncateTable)."""
    r = check(sql, P)
    assert not r.ok
    assert (r.rule_id, r.category) == ("G04", SECURITY), r.message


@pytest.mark.parametrize("sql", ["SELECT trunc(1.5)", "SELECT truncate(1.5)",
                                 "SELECT truncate(price, 1) FROM olist.orders",
                                 "SELECT count(*) FROM olist.orders WHERE trunc(price) > 10"])
def test_trunc_function_allowed_in_expressions(sql):
    r = check(sql, P)
    assert r.ok, (r.rule_id, r.message)
    assert "TRUNC(" in r.sql and "TRUNCATE" not in r.sql   # regenerated as PostgreSQL's trunc()


@pytest.mark.parametrize("sql", ["SELECT * FROM truncate(1.5) AS t", "SELECT * FROM trunc(1.5) AS t"])
def test_trunc_function_not_a_from_item(sql):
    r = check(sql, P)
    assert not r.ok
    assert (r.rule_id, r.category) == ("G07", SECURITY), r.message


@pytest.mark.parametrize("fn", ["regexp_match(x, 'a')", "regexp_split_to_array(x, ',')",
                                "regexp_matches(x, 'a')"])
def test_other_regex_functions_stay_rejected(fn):
    r = check(f"SELECT {fn} FROM olist.orders", P)
    assert not r.ok and r.rule_id == "G08"

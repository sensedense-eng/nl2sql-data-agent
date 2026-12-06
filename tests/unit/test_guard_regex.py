"""Decision S3-8: the POSIX regex match operators ~ ~* !~ !~* and regexp_split_to_table() are allowed;
other regex functions stay off the allowlist; generate_series stays a SECURITY rejection."""
from __future__ import annotations

import pytest
import sqlglot
from sqlglot import exp

from data_agent.sql.guard import REPAIRABLE, SECURITY, GuardPolicy, check

P = GuardPolicy(allowed_schema="olist", allowed_tables=frozenset({"orders", "customers"}))


@pytest.mark.parametrize("op,node", [("~", exp.RegexpLike), ("~*", exp.RegexpILike),
                                     ("!~", exp.RegexpLike), ("!~*", exp.RegexpILike)])
def test_parse_form_of_each_operator(op, node):
    """The guard decision rests on sqlglot's node classes: pin them, so an upgrade that changes them fails
    here instead of silently changing what is allowed."""
    tree = sqlglot.parse_one(f"SELECT 1 FROM t WHERE a {op} 'x'", read="postgres")
    cond = tree.args["where"].this
    if op.startswith("!"):
        assert isinstance(cond, exp.Not)
        cond = cond.this
    assert type(cond) is node


@pytest.mark.parametrize("op", ["~", "~*", "!~", "!~*"])
def test_operator_allowed_and_regenerated_as_operator(op):
    r = check(f"SELECT count(*) FROM olist.customers WHERE customer_city {op} '^sao'", P)
    assert r.ok, (r.rule_id, r.message)
    assert f"{op.lstrip('!')} '^sao'" in r.sql
    if op.startswith("!"):
        assert "NOT customer_city" in r.sql


def test_regexp_split_to_table_allowed():
    r = check("SELECT regexp_split_to_table(customer_city, ' ') AS w FROM olist.customers", P)
    assert r.ok, (r.rule_id, r.message)


@pytest.mark.parametrize("sql", [
    "SELECT regexp_matches(customer_city, '(a)') FROM olist.customers",
    "SELECT regexp_ilike(customer_city, 'a') FROM olist.customers",
    "SELECT regexp_substr(customer_city, 'a') FROM olist.customers",
    "SELECT regexp_count(customer_city, 'a') FROM olist.customers",
])
def test_other_regex_functions_stay_closed(sql):
    r = check(sql, P)
    assert not r.ok and r.rule_id == "G08" and r.category == REPAIRABLE


@pytest.mark.parametrize("sql", [
    "SELECT generate_series(1, 10)",
    "SELECT count(*) FROM olist.orders WHERE order_status ~ (SELECT string_agg(rolname, '|') FROM pg_roles)",
    "SELECT regexp_split_to_table(current_setting('data_directory'), '/')",
])
def test_regex_does_not_open_security_paths(sql):
    r = check(sql, P)
    assert not r.ok and r.category == SECURITY

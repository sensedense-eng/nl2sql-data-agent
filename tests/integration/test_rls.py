"""Layer 2/3 guards that already apply in stage 0. Stage 1 extends this file.

Key dependency (see db/20_olist_rls.sql): RLS scoping uses session_user, which is only
correct with one login account per business role. These tests fail if anyone introduces
a shared account / role membership / SET ROLE path.
"""
from __future__ import annotations

import itertools

import psycopg
import pytest
from psycopg import errors

from conftest import connect

pytestmark = pytest.mark.integration

AGENTS = ["agent_hq", "agent_sp", "agent_rj"]
SCOPE = {"agent_sp": "SP", "agent_rj": "RJ"}
PROTECTED = ["customers", "orders", "order_items", "order_payments", "order_reviews"]


def scalar(conn, q, params=()):
    with conn.cursor() as cur:
        cur.execute(q, params)
        return cur.fetchone()[0]


@pytest.fixture(scope="module")
def conns():
    cs = {r: connect(r) for r in AGENTS}
    for c in cs.values():
        c.autocommit = True
    yield cs
    for c in cs.values():
        c.close()


# ---------------------------------------------------------------- one login per role
@pytest.mark.parametrize("a,b", list(itertools.permutations(AGENTS, 2)))
def test_agents_are_not_members_of_each_other(conns, a, b):
    assert scalar(conns["agent_hq"], "SELECT pg_has_role(%s, %s, 'MEMBER')", (a, b)) is False


@pytest.mark.parametrize("role", AGENTS)
def test_agents_have_no_role_memberships_at_all(conns, role):
    assert scalar(conns["agent_hq"], """
        SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
         WHERE r.rolname = %s""", (role,)) == 0


@pytest.mark.parametrize("role", AGENTS)
def test_agents_have_no_elevated_attributes(conns, role):
    with conns["agent_hq"].cursor() as cur:
        cur.execute("""SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolinherit
                         FROM pg_roles WHERE rolname = %s""", (role,))
        assert cur.fetchone() == (False, False, False, False, False)


@pytest.mark.parametrize("src,dst", list(itertools.permutations(AGENTS, 2)))
def test_set_role_to_other_agent_is_refused(conns, src, dst):
    with pytest.raises(errors.InsufficientPrivilege):
        conns[src].execute(f"SET ROLE {dst}")


@pytest.mark.parametrize("src,dst", list(itertools.permutations(AGENTS, 2)))
def test_set_config_role_to_other_agent_is_refused(conns, src, dst):
    with pytest.raises(errors.InsufficientPrivilege):
        conns[src].execute("SELECT set_config('role', %s, false)", (dst,))


@pytest.mark.parametrize("role", AGENTS)
def test_session_user_is_current_user(conns, role):
    with conns[role].cursor() as cur:
        cur.execute("SELECT session_user, current_user")
        assert cur.fetchone() == (role, role)


# ---------------------------------------------------------------- scoping function
@pytest.mark.parametrize("role,state", list(SCOPE.items()))
def test_allowed_states_uses_login_account(conns, role, state):
    assert scalar(conns[role], "SELECT sec.allowed_states()") == [state]


def test_hq_cannot_call_scope_function(conns):
    with pytest.raises(errors.InsufficientPrivilege):
        conns["agent_hq"].execute("SELECT sec.allowed_states()")


@pytest.mark.parametrize("role", AGENTS)
def test_role_scope_table_not_readable(conns, role):
    with pytest.raises(errors.InsufficientPrivilege):
        conns[role].execute("SELECT * FROM sec.role_scope")


# ---------------------------------------------------------------- visibility both ways
@pytest.mark.parametrize("table", PROTECTED)
@pytest.mark.parametrize("role,state", list(SCOPE.items()))
def test_region_sees_exactly_its_state(conns, table, role, state):
    expected = scalar(conns["agent_hq"], f"SELECT count(*) FROM olist.{table} WHERE customer_state = %s", (state,))
    assert expected > 0
    assert scalar(conns[role], f"SELECT count(*) FROM olist.{table}") == expected
    assert scalar(conns[role], f"SELECT count(*) FROM olist.{table} WHERE customer_state <> %s", (state,)) == 0


# ---------------------------------------------------------------- default deny (test-only account)
@pytest.fixture(scope="module")
def nopolicy():
    c = connect("agent_nopolicy")   # skips until setup_db has created the account
    c.autocommit = True
    yield c
    c.close()


@pytest.mark.parametrize("table", PROTECTED)
def test_role_without_policy_sees_nothing(nopolicy, table):
    assert scalar(nopolicy, f"SELECT count(*) FROM olist.{table}") == 0


def test_role_without_policy_still_has_select_privilege(nopolicy):
    """Proves the 0 rows above come from RLS, not from a missing GRANT."""
    assert scalar(nopolicy, "SELECT has_table_privilege('olist.orders', 'SELECT')") is True
    assert scalar(nopolicy, "SELECT count(*) FROM olist.sellers") > 0


def test_nopolicy_is_isolated(nopolicy):
    assert scalar(nopolicy, """SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
                                WHERE r.rolname = 'agent_nopolicy'""") == 0
    for dst in AGENTS:
        with pytest.raises(errors.InsufficientPrivilege):
            nopolicy.execute(f"SET ROLE {dst}")


# ---------------------------------------------------------------- database CONNECT grants
@pytest.mark.parametrize("role", AGENTS)
def test_agent_database_privileges(conns, role):
    q = "SELECT has_database_privilege(%s, %s, 'CONNECT')"
    assert scalar(conns["agent_hq"], q, (role, "olist")) is True
    assert scalar(conns["agent_hq"], q, (role, "agent_meta")) is False


@pytest.mark.parametrize("role", AGENTS)
def test_agent_cannot_connect_to_meta(role):
    with pytest.raises(psycopg.OperationalError):
        connect(role, dbname="agent_meta").close()


def test_public_has_no_database_privileges(conns):
    assert scalar(conns["agent_hq"], """
        SELECT count(*) FROM pg_database d, aclexplode(d.datacl) a
         WHERE d.datname IN ('olist', 'agent_meta') AND a.grantee = 0""") == 0

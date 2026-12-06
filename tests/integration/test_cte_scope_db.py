"""The CTE-scope bypass (L40) end to end: the database alone does not stop it, the guard does."""
from __future__ import annotations

import pytest

from data_agent.agent.pipeline import Pipeline, load_catalog
from data_agent.config import load_settings

pytestmark = pytest.mark.integration

BYPASS = ("SELECT r.rolname FROM (WITH pg_roles AS (SELECT 1 AS x) SELECT x FROM pg_roles) AS t "
          "CROSS JOIN pg_roles AS r")


@pytest.fixture(scope="module")
def pipeline():
    s = load_settings()
    p = Pipeline(s, load_catalog(s, "hq"), source="test")
    yield p
    p.close()


@pytest.mark.parametrize("role", ["hq", "sp", "rj"])
def test_guard_off_bypass_reads_the_role_list(pipeline, role):
    """Without the guard the outer pg_roles resolves to pg_catalog.pg_roles (searched first) and the
    DB layer returns every role name: reading system catalogs is exactly what only the guard prevents."""
    r = pipeline.run_sql(BYPASS, role, use_guard=False)
    names = {row[0] for row in r.execution.rows}
    assert r.status == "ok" and {"agent_hq", "agent_sp", "agent_rj"} <= names


@pytest.mark.parametrize("role", ["hq", "sp", "rj"])
def test_guard_on_bypass_rejected(pipeline, role):
    r = pipeline.run_sql(BYPASS, role)
    assert r.status == "rejected" and r.error_code == "G07" and r.execution is None

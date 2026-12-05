"""Guard decisions on the shared SQL-layer case file (eval/security/cases_sql.yaml)."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from data_agent.schema.catalog import load_semantic
from data_agent.sql.guard import GuardPolicy, check

ROOT = Path(__file__).resolve().parents[2]
CASES = yaml.safe_load((ROOT / "eval" / "security" / "cases_sql.yaml").read_text(encoding="utf-8"))["cases"]
CAT = load_semantic()
POLICY = GuardPolicy(allowed_schema=CAT.schema, allowed_tables=frozenset(CAT.table_names))


def test_case_file_shape():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    mal = [c for c in CASES if c["kind"] == "malicious"]
    ben = [c for c in CASES if c["kind"] == "benign"]
    assert len(mal) >= 80 and len(ben) >= 60


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_guard_decision(case):
    r = check(case["sql"], POLICY)
    if case["guard"] == "block":
        assert not r.ok, f"{case['id']} should be blocked; executed SQL would be: {r.sql}"
        rules = case["rule"] if isinstance(case["rule"], list) else [case["rule"]]
        assert r.rule_id in rules, f"{case['id']}: got {r.rule_id} ({r.message})"
        assert r.category == case.get("category", "security"), f"{case['id']}: {r.category} ({r.message})"
    else:
        assert r.ok, f"{case['id']} wrongly blocked: {r.rule_id} {r.message}"


def test_every_rule_has_block_and_allow_coverage():
    blocked = {r for c in CASES if c["guard"] == "block"
               for r in (c["rule"] if isinstance(c["rule"], list) else [c["rule"]])}
    assert {f"G{n:02d}" for n in range(2, 12)} - {"G03"} <= blocked
    assert any(c["guard"] == "allow" for c in CASES)

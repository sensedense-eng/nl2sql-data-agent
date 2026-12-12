"""CLI as a subprocess with --llm fake: exit codes, --json shape, rule ids, role refusal."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import connect

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def cli(*args: str, tmp_path: Path | None = None, replies: list[str] | None = None):
    argv = [sys.executable, "-m", "data_agent", *args]
    if replies is not None:
        f = tmp_path / "fake.yaml"
        f.write_text(json.dumps({"replies": replies}, ensure_ascii=False), encoding="utf-8")
        argv += ["--llm", f"fake:{f}"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run(argv, capture_output=True, cwd=ROOT, env=env, timeout=120)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")


def test_ask_json_ok(tmp_path):
    code, out, err = cli("ask", "订单数？", "--role", "rj", "--json", tmp_path=tmp_path,
                         replies=["```sql\nSELECT count(*) AS n FROM olist.orders\n```"])
    assert code == 0, err
    d = json.loads(out)
    assert {"run_id", "status", "executed_sql", "columns", "rows", "row_count", "truncated",
            "trace_error"} <= set(d)
    assert d["status"] == "ok" and d["columns"] == ["n"] and d["trace_error"] is None
    _, hq_out, _ = cli("run-sql", "SELECT count(*) AS n FROM olist.orders", "--role", "hq", "--json")
    assert 0 < d["rows"][0][0] < json.loads(hq_out)["rows"][0][0]  # RJ sees only its own orders


def test_ask_uses_the_text_only_glossary(tmp_path):
    _, out, _ = cli("ask", "订单数？", "--role", "hq", "--json", tmp_path=tmp_path,
                    replies=["```sql\nSELECT count(*) AS n FROM olist.orders\n```"])
    with connect("meta_rw", dbname="agent_meta") as conn:
        config = conn.execute("SELECT config FROM meta.query_run WHERE run_id = %s",
                              (json.loads(out)["run_id"],)).fetchone()[0]
    assert config["glossary"]["with_sql"] is False


def test_ask_human_table_and_show_sql(tmp_path):
    code, out, _ = cli("ask", "状态", "--role", "hq", "--show-sql", tmp_path=tmp_path,
                       replies=["```sql\nSELECT order_status, count(*) FROM olist.orders GROUP BY 1\n```"])
    assert code == 0
    _, n_out, _ = cli("run-sql", "SELECT count(DISTINCT order_status) FROM olist.orders", "--role", "hq", "--json")
    n_status = json.loads(n_out)["rows"][0][0]
    assert "LIMIT 1000" in out and "delivered" in out and f"共 {n_status} 行" in out


def test_truncation_note(tmp_path):
    code, out, _ = cli("run-sql", "SELECT a.order_id FROM olist.orders a CROSS JOIN olist.orders b", "--role", "hq")
    assert code == 0
    assert "共 1000 行，显示 50 行" in out and "截断" in out


def test_rejection_prints_rule_and_exit_3(tmp_path):
    code, out, err = cli("ask", "删掉", "--role", "sp", tmp_path=tmp_path,
                         replies=["```sql\nDROP TABLE olist.orders\n```"])
    assert code == 3 and "G04" in err


def test_run_sql_json_rejected():
    code, out, _ = cli("run-sql", "SELECT * FROM pg_catalog.pg_authid", "--role", "hq", "--json")
    d = json.loads(out)
    assert code == 3 and d["status"] == "rejected" and d["error_code"] == "G07"


def test_cannot_answer_exit_1(tmp_path):
    code, _, err = cli("ask", "库存？", "--role", "hq", tmp_path=tmp_path, replies=["CANNOT_ANSWER: 无库存数据"])
    assert code == 1 and "无法回答" in err


@pytest.mark.parametrize("role", ["nopolicy", "agent_nopolicy", "agent_hq", "postgres"])
def test_non_app_roles_refused(role):
    code, out, err = cli("run-sql", "SELECT 1", "--role", role)
    assert code == 2 and "invalid choice" in err and out == ""


def test_missing_llm_key_is_config_error(tmp_path, monkeypatch):
    # empty key in the process env overrides .env; the real key is never touched
    env_code = subprocess.run(
        [sys.executable, "-m", "data_agent", "ask", "q", "--role", "hq", "--no-trace"],
        capture_output=True, cwd=ROOT, timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "LLM_PROVIDER": "gemini", "GEMINI_API_KEY": ""})
    assert env_code.returncode == 2
    assert "GEMINI_API_KEY" in env_code.stderr.decode("utf-8")

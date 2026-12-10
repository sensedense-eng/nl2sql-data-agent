"""Official BIRD baseline prompt (Q6): rendering rule, hashes, extraction (stage 3, F2-1 calibration)."""
from __future__ import annotations

import pytest

from data_agent.bird import official_prompt as op
from data_agent.bird.lock import REAL_LOCK_PATH, load_lock
from data_agent.sql.generator import build_messages, extract_sql

TEMPLATE = "Engine: {engine}\nSchema:\n{schema}\nQuestion:\n{question_block}\n\nInstructions:\nanswer"


def official_script_rule(template, schema, gold):
    """validate_baseline_inference.py lines 65-67, transcribed verbatim."""
    block = (gold['evidence'] + '\n' if gold['evidence'] else '') + gold['question']
    return template.format(engine="PostgreSQL", schema=schema, question_block=block)


@pytest.mark.parametrize("evidence", ["", "x refers to y = 1", "{braces} are literal"])
def test_render_equals_the_official_rule(evidence):
    gold = {"evidence": evidence, "question": "How many {things}?"}
    assert op.render(TEMPLATE, "CREATE TABLE t (a int)", gold["question"], evidence) == \
        official_script_rule(TEMPLATE, "CREATE TABLE t (a int)", gold)


def test_prompt_set_is_one_user_message_with_the_db_schema():
    ps = op.prompt_set(TEMPLATE, {"db1": "S1", "db2": "S2"}, "db2")
    msgs = build_messages("Q?", "our catalog text, ignored", evidence="E", prompts=ps)
    assert msgs == [{"role": "user", "content": "Engine: PostgreSQL\nSchema:\nS2\nQuestion:\nE\nQ?\n\nInstructions:\nanswer"}]
    assert ps.version == op.VERSION and ps.last_sql_block


def test_locked_hashes_are_the_official_ones():
    files = load_lock(REAL_LOCK_PATH)["files"]
    assert files[op.TEMPLATE]["sha256"] == op.TEMPLATE_SHA256
    assert files[op.SCHEMAS]["sha256"] == op.SCHEMA_SHA256_POSTGRESQL


def test_last_block_extraction():
    reply = "Step 1:\n```sql\nSELECT 1\n```\nFinal:\n```sql\nSELECT 2;\n```"
    assert extract_sql(reply).error_code == "multiple_sql"            # our default stays strict
    e = extract_sql(reply, last=True)
    assert (e.sql, e.error_code, e.detail) == ("SELECT 2", None, "last of 2 code blocks")


@pytest.mark.bird_full
def test_real_files_load_and_render():
    template, schemas = op.load_official()
    assert len(schemas) == 11
    p = op.render(template, schemas["formula_1"], "Q?", "")
    assert "Database Engine:\nPostgreSQL" in p and "Question:\nQ?\n\nInstructions:" in p


def test_tampered_file_is_refused(tmp_path, monkeypatch):
    import hashlib
    t = tmp_path / op.TEMPLATE
    t.parent.mkdir(parents=True)
    t.write_text("not the template {engine}{schema}{question_block}", encoding="utf-8")
    raw = t.read_bytes()
    lock = {"files": {op.TEMPLATE: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}}
    monkeypatch.setattr(op, "verify", lambda rel, lock: tmp_path / rel)
    with pytest.raises(op.OfficialPromptError, match="TEMPLATE_SHA256"):
        op.load_official(lock)

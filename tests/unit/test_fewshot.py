"""+F few-shot retrieval (task T5, docs/fewshot_plan.md): BM25, diversity rules, leak refusal, block format."""
from __future__ import annotations

import json

import pytest

from data_agent.bird.fewshot import HEADER, FewShot, FewShotError, load_fewshot, load_pool, skeleton


def _pool(tmp_path, rows):
    p = tmp_path / "pool.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return p


ROWS = [
    {"db_id": "shop", "question": "How many orders were shipped to Paris?", "evidence": "", "sql":
     "SELECT COUNT(*) FROM orders WHERE city = 'Paris'"},
    {"db_id": "shop", "question": "How many orders were shipped to Rome?", "evidence": "", "sql":
     "SELECT COUNT(*) FROM orders WHERE city = 'Rome'"},                          # same skeleton as row 0
    {"db_id": "shop", "question": "Which orders were shipped late to Paris?", "evidence": "late refers to delay > 0",
     "sql": "SELECT id FROM orders WHERE city = 'Paris' AND delay > 0"},
    {"db_id": "shop", "question": "Average price of orders shipped to Paris", "evidence": "", "sql":
     "SELECT AVG(price) FROM orders WHERE city = 'Paris'"},
    {"db_id": "zoo", "question": "How many animals were shipped to Paris zoo?", "evidence": "", "sql":
     "SELECT COUNT(*) FROM animals AS T1 WHERE T1.dest = 'Paris'"},
    {"db_id": "films", "question": "Who directed the film?", "evidence": "", "sql": "SELECT director FROM films"},
]


def test_skeleton_blanks_literals_and_names():
    assert skeleton("SELECT a FROM t WHERE c = 'x'") == skeleton("SELECT b FROM u WHERE d = 'y'")
    assert skeleton("SELECT a FROM t WHERE c = 1") != skeleton("SELECT COUNT(a) FROM t WHERE c = 1")


def test_retrieval_is_deterministic_and_diverse(tmp_path):
    fs = load_fewshot([], _pool(tmp_path, ROWS))
    r1 = fs.examples("How many orders were shipped to Paris?")
    r2 = fs.examples("How many orders were shipped to Paris?")
    assert r1.block == r2.block and r1.picked == r2.picked
    ids = [p["pool_idx"] for p in r1.picked]
    assert len(ids) == 3
    assert ids[0] == 0                       # best match first
    assert 1 not in ids                      # same skeleton as 0: skipped
    assert sum(1 for p in r1.picked if p["db_id"] == "shop") <= 2   # at most 2 per train database
    assert 4 in ids                          # a third database fills the slot


def test_block_format(tmp_path):
    fs = load_fewshot([], _pool(tmp_path, ROWS))
    b = fs.examples("Which orders were shipped late to Paris?").block
    assert b.startswith(HEADER)
    assert "Question: Which orders were shipped late to Paris?\nEvidence: late refers to delay > 0\nSQL:\n```sql\n" in b
    assert b.count("```sql") == 3
    assert "Evidence: \n" not in b           # empty evidence is left out


def test_no_match_gives_empty_block(tmp_path):
    fs = load_fewshot([], _pool(tmp_path, ROWS))
    r = fs.examples("zzz qqq")
    assert r.block == "" and r.picked == []


def test_pool_with_evaluation_database_is_refused(tmp_path):
    with pytest.raises(FewShotError, match="evaluation databases"):
        load_pool(_pool(tmp_path, ROWS), forbidden_dbs={"zoo", "california_schools"})


def test_missing_or_empty_pool(tmp_path):
    with pytest.raises(FewShotError, match="missing"):
        load_pool(tmp_path / "none.jsonl")
    with pytest.raises(FewShotError, match="empty"):
        load_pool(_pool(tmp_path, []))


def test_config_records_pool_hash_and_params(tmp_path):
    fs = load_fewshot([], _pool(tmp_path, ROWS))
    c = fs.config()
    assert c["pool_size"] == 6 and len(c["pool_sha256"]) == 64
    assert c["params"] == {"k": 3, "max_per_db": 2, "bm25_k1": 1.5, "bm25_b": 0.75}


def test_k_param(tmp_path):
    fs = FewShot(*load_pool(_pool(tmp_path, ROWS)), params={"k": 1, "max_per_db": 2, "bm25_k1": 1.5, "bm25_b": 0.75})
    assert len(fs.examples("orders shipped to Paris").picked) == 1

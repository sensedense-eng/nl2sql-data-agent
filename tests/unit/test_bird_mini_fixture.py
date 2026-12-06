"""The synthetic CI fixture tests/fixtures/bird_mini/ (stage 2, T12): self-made, BIRD-shaped, locked.

No database. Checks that the committed files equal a fresh build of scripts/make_bird_mini.py, that the
real loaders and the real prepare step accept them, and that nothing in them comes from BIRD.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from data_agent.bird.data import column_descriptions, load_items, tables_by_db
from data_agent.bird.lock import REAL_LOCK_PATH, load_lock, sha256_file
from data_agent.config import PROJECT_ROOT

FIX = PROJECT_ROOT / "tests" / "fixtures" / "bird_mini"
FIX_LOCK = FIX / "data_lock.json"


@pytest.fixture(scope="module")
def lock():
    return load_lock(FIX_LOCK)


def test_committed_files_equal_a_fresh_build():
    r = subprocess.run([sys.executable, "-I", str(PROJECT_ROOT / "scripts" / "make_bird_mini.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_real_loaders_accept_the_fixture(lock):
    items, sha = load_items(lock, FIX)
    assert len(items) == 12 and sha == lock["files"]["questions.jsonl"]["sha256"]
    assert {it.difficulty for it in items} == {"simple", "moderate", "challenging"}
    assert tables_by_db(lock, FIX) == {"shop_mini": ("patron", "sale", "item_code"),
                                       "league_mini": ("club", "game", "scorer")}
    descs, enc = column_descriptions("shop_mini", lock, FIX)
    assert enc == {"patron": "utf-8", "item_code": "utf-8", "sale": "utf-8-sig"}      # one BOM file
    assert descs["sale"]["amount"] == "the amount of the sale"


def test_real_prepare_step_reproduces_the_locked_import_copy(lock, tmp_path):
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    from prepare_bird_dump import prepare
    imp = lock["import"]
    rep = prepare(FIX / imp["source"], tmp_path / "out.sql", owner=imp["removed_owner_to"]["owner"],
                  expected_removed=imp["removed_owner_to"]["count"])
    assert rep["output_sha256"] == lock["files"]["import/BIRD_dev.noowner.sql"]["sha256"]
    assert rep["copy_rows"] == imp["copy_rows"] and imp["copy_rows_total"] == 38


def test_nothing_comes_from_bird(lock):
    real = load_lock(REAL_LOCK_PATH)
    real_tables = {t.split(".", 1)[1].strip('"') for t in real["import"]["copy_rows"]}
    real_dbs = {p.split("/")[3] for p in real["files"] if p.startswith("minidev_2024/MINIDEV/dev_databases/")}
    fix_tables = {t.split(".", 1)[1] for t in lock["import"]["copy_rows"]}
    assert real_tables and real_dbs and not fix_tables & real_tables
    assert not set(tables_by_db(lock, FIX)) & real_dbs
    real_hashes = {e["sha256"] for e in real["files"].values()}
    assert not {sha256_file(FIX / rel) for rel in lock["files"] if (FIX / rel).exists()} & real_hashes
    assert lock["import"]["removed_owner_to"]["owner"] != real["import"]["removed_owner_to"]["owner"]

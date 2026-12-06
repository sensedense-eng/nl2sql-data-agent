"""smoke subset (T3): deterministic, stratified by db then difficulty; the committed list is reproducible."""
from __future__ import annotations

import random
from collections import Counter

import pytest

from data_agent.bird.data import BirdItem, load_items
from data_agent.bird.subset import (MIN_PER_DB, SIZE, SMOKE_PATH, db_quotas, largest_remainder, read_ids,
                                    render, smoke_ids)


def synthetic(n=500, seed=1):
    rng = random.Random(seed)
    dbs = [f"db{i}" for i in range(11)]
    weights = [86, 69, 55, 50, 49, 46, 37, 32, 31, 31, 14]
    out = []
    for i in range(n):
        db = rng.choices(dbs, weights)[0]
        diff = "simple" if i % 60 == 7 else "moderate" if i % 15 == 3 else "challenging"
        out.append(BirdItem(i, db, f"q{i}", "", "SELECT 1", diff))
    return out


def test_largest_remainder_sums_and_is_proportional():
    q = largest_remainder({"a": 460, "b": 32, "c": 8}, 50)
    assert q == {"a": 46, "b": 3, "c": 1} and sum(q.values()) == 50
    assert largest_remainder({"a": 1, "b": 1}, 1) == {"a": 1, "b": 0}  # tie broken by key


def test_db_quotas_respect_minimum():
    q = db_quotas({"big": 480, "s1": 10, "s2": 10}, 50, 3)
    assert sum(q.values()) == 50 and q["s1"] >= 3 and q["s2"] >= 3


def test_smoke_ids_deterministic_and_stratified():
    items = synthetic()
    ids = smoke_ids(items)
    assert ids == smoke_ids(items) and len(set(ids)) == SIZE
    assert ids != smoke_ids(items, seed=7)
    by = {i.question_id: i for i in items}
    dbs = Counter(by[i].db_id for i in ids)
    assert len(dbs) == 11 and min(dbs.values()) >= MIN_PER_DB
    diffs = Counter(by[i].difficulty for i in ids)
    assert diffs["simple"] >= 1 and diffs["moderate"] >= 1


@pytest.mark.bird_full
def test_committed_smoke_list_is_reproducible():
    items, sha = load_items()
    ids = smoke_ids(items)
    assert read_ids() == ids
    assert SMOKE_PATH.read_text(encoding="utf-8") == render(ids, items, sha)

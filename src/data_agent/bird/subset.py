"""smoke subset: 50 of the 500 items, stratified by db_id first, then by difficulty (task T3, decision S2-3).

Why not by difficulty alone (design.md section 3.2): the 2026 revision labels 460 of 500 items
challenging, 32 moderate, 8 simple, so a 50-item difficulty-proportional sample would be 46/3/1.

Method (deterministic for a given seed and item list):
1. one simple and one moderate item are drawn first, so both appear at least once;
2. per-db quotas for the remaining 48: largest remainder on 48 * share, at least MIN_PER_DB per db
   (deficits are taken from the largest quotas), counting the two items of step 1 against their db;
3. inside each db the rest of the quota is split over difficulties by largest remainder, and items are
   drawn without replacement with random.Random(seed), strata and items visited in sorted order.
The id list is committed to eval/bird/smoke_ids.txt; a test regenerates it and compares.
"""
from __future__ import annotations

import random
from collections import defaultdict
from pathlib import Path
from typing import Sequence

from data_agent.bird.data import DIFFICULTIES, BirdItem
from data_agent.config import PROJECT_ROOT

SMOKE_PATH = PROJECT_ROOT / "eval" / "bird" / "smoke_ids.txt"
SEED = 20261206
SIZE = 50
MIN_PER_DB = 3


def largest_remainder(weights: dict[str, int], total: int) -> dict[str, int]:
    """Integer quotas proportional to weights that sum to total (ties broken by key)."""
    s = sum(weights.values())
    if s == 0 or total == 0:
        return {k: 0 for k in weights}
    exact = {k: total * w / s for k, w in weights.items()}
    out = {k: int(v) for k, v in exact.items()}
    rest = total - sum(out.values())
    for k in sorted(weights, key=lambda k: (-(exact[k] - out[k]), k))[:rest]:
        out[k] += 1
    return out


def db_quotas(counts: dict[str, int], total: int, minimum: int) -> dict[str, int]:
    q = largest_remainder(counts, total)
    for db in sorted(q):
        while q[db] < min(minimum, counts[db]):
            donor = max((d for d in q if q[d] > minimum), key=lambda d: (q[d], d))
            q[donor] -= 1
            q[db] += 1
    return q


def smoke_ids(items: Sequence[BirdItem], *, seed: int = SEED, size: int = SIZE,
              min_per_db: int = MIN_PER_DB) -> list[int]:
    rng = random.Random(seed)
    chosen: list[BirdItem] = []
    for diff in ("simple", "moderate"):
        pool = sorted((it for it in items if it.difficulty == diff), key=lambda it: it.question_id)
        if pool:
            chosen.append(rng.choice(pool))
    by_db: dict[str, list[BirdItem]] = defaultdict(list)
    for it in items:
        by_db[it.db_id].append(it)
    quotas = db_quotas({db: len(v) for db, v in by_db.items()}, size, min_per_db)
    taken = {it.question_id for it in chosen}
    for db in sorted(by_db):
        need = quotas[db] - sum(1 for it in chosen if it.db_id == db)
        rest = [it for it in by_db[db] if it.question_id not in taken]
        strata = {d: sorted((it for it in rest if it.difficulty == d), key=lambda it: it.question_id)
                  for d in DIFFICULTIES}
        per = largest_remainder({d: len(v) for d, v in strata.items()}, max(need, 0))
        for d in DIFFICULTIES:
            chosen += rng.sample(strata[d], per[d])
    ids = sorted(it.question_id for it in chosen)
    if len(ids) != size or len(set(ids)) != size:
        raise AssertionError(f"smoke subset has {len(ids)} ids ({len(set(ids))} unique), expected {size}")
    return ids


def render(ids: list[int], items: Sequence[BirdItem], questions_sha256: str) -> str:
    by_id = {it.question_id: it for it in items}
    lines = [
        "# BIRD mini-dev smoke subset (stage 2, task T3; src/data_agent/bird/subset.py)",
        f"# seed {SEED}; {SIZE} items; stratified by db_id (min {MIN_PER_DB} per db), then difficulty;",
        "# at least one simple and one moderate item.",
        f"# questions file sha256 {questions_sha256}",
        "# question_id  db_id  difficulty",
    ]
    lines += [f"{i}\t{by_id[i].db_id}\t{by_id[i].difficulty}" for i in ids]
    return "\n".join(lines) + "\n"


def read_ids(path: Path = SMOKE_PATH) -> list[int]:
    return [int(line.split()[0]) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]

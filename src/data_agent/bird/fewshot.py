"""Few-shot examples from BIRD train for configuration +F (task T5, design D8, docs/fewshot_plan.md).

The pool is data/bird/train/fewshot_pool.jsonl, built by scripts/bird_fewshot_prepare.py from the filtered
BIRD train questions: transpiled to PostgreSQL, dialect-risk filtered, guard-checked, leak-checked against
mini-dev. Examples come only from this pool; mini-dev is never indexed (load_pool refuses a pool that holds
any evaluation database).

Retrieval (decisions F-2): BM25 over the words of question + evidence (same word split as the value hints,
English stopwords removed); ranked by score, ties by pool order; at most `max_per_db` examples from one train
database and one per SQL skeleton (SQL with literals and identifiers blanked); k examples.
Block (F-3): placed where the value hints went (after the schema, before evidence and question), so
configuration A's prompt is unchanged when the block is empty.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import sqlglot
from sqlglot import exp

from data_agent.config import PROJECT_ROOT
from data_agent.values.index import words

POOL_PATH = PROJECT_ROOT / "data" / "bird" / "train" / "fewshot_pool.jsonl"
VERSION = "fewshot-v1"
PARAMS: dict[str, Any] = {"k": 3, "max_per_db": 2, "bm25_k1": 1.5, "bm25_b": 0.75}
HEADER = ("Examples from other databases (they show SQL patterns only; their tables and columns do not exist "
          "in this database):")
STOPWORDS = frozenset("""a an and are as at be been by did do does for from had has have how i in is it its
of on or that the their them there these this those to was were what when where which who whom whose why
with list name give tell show please""".split())


class FewShotError(ValueError):
    pass


@dataclass(frozen=True)
class Example:
    idx: int            # line number in the pool (0-based)
    db_id: str
    question: str
    evidence: str
    sql: str


def terms(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOPWORDS]


def skeleton(sql: str) -> str:
    """SQL with literals -> ? and identifiers -> x, so two examples that differ only in names/values match."""
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError):
        return re.sub(r"'[^']*'|\b\w+\b", "x", sql.casefold())
    tree = tree.transform(lambda n: exp.Placeholder() if isinstance(n, exp.Literal) else
                          exp.to_identifier("x") if isinstance(n, exp.Identifier) else n)
    return tree.sql(dialect="postgres")


def load_pool(path: Path = POOL_PATH, forbidden_dbs: Iterable[str] = ()) -> tuple[list[Example], str]:
    """(examples, sha256 of the file). Refuses a pool holding any forbidden (evaluation) database."""
    if not path.is_file():
        raise FewShotError(f"{path} missing: run scripts/bird_fewshot_prepare.py")
    raw = path.read_bytes()
    out = []
    for i, line in enumerate(raw.decode("utf-8").splitlines()):
        if line.strip():
            r = json.loads(line)
            out.append(Example(i, r["db_id"], r["question"], r.get("evidence") or "", r["sql"]))
    leaked = sorted({e.db_id for e in out} & set(forbidden_dbs))
    if leaked:
        raise FewShotError(f"few-shot pool contains evaluation databases {leaked}: refused")
    if not out:
        raise FewShotError(f"{path} is empty")
    return out, hashlib.sha256(raw).hexdigest()


@dataclass
class FewShotResult:
    block: str
    picked: list[dict[str, Any]]

    @property
    def chars(self) -> int:
        return len(self.block)

    def trace(self) -> dict[str, Any]:
        return {"version": VERSION, "chars": self.chars, "examples": self.picked}


@dataclass
class FewShot:
    pool: list[Example]
    pool_sha256: str
    params: dict[str, Any] = field(default_factory=lambda: dict(PARAMS))

    def __post_init__(self) -> None:
        self._tf = [Counter(terms(f"{e.question} {e.evidence}")) for e in self.pool]
        self._len = [sum(tf.values()) for tf in self._tf]
        self._avg = sum(self._len) / len(self._len) if self._len else 0.0
        df: Counter[str] = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = len(self.pool)
        self._idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self._skel: dict[int, str] = {}

    def config(self) -> dict[str, Any]:
        return {"version": VERSION, "pool_sha256": self.pool_sha256, "pool_size": len(self.pool),
                "params": self.params}

    def scores(self, question: str, evidence: str = "") -> list[tuple[float, int]]:
        q = set(terms(f"{question} {evidence}"))
        k1, b = self.params["bm25_k1"], self.params["bm25_b"]
        out = []
        for i, tf in enumerate(self._tf):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += self._idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * self._len[i] / self._avg))
            if s > 0:
                out.append((s, i))
        out.sort(key=lambda x: (-x[0], x[1]))
        return out

    def _skeleton(self, i: int) -> str:
        if i not in self._skel:
            self._skel[i] = skeleton(self.pool[i].sql)
        return self._skel[i]

    def examples(self, question: str, evidence: str = "") -> FewShotResult:
        k, per_db = self.params["k"], self.params["max_per_db"]
        picked: list[tuple[float, Example]] = []
        dbs: Counter[str] = Counter()
        skels: set[str] = set()
        for s, i in self.scores(question, evidence):
            e = self.pool[i]
            if dbs[e.db_id] >= per_db:
                continue
            sk = self._skeleton(i)
            if sk in skels:
                continue
            picked.append((s, e))
            dbs[e.db_id] += 1
            skels.add(sk)
            if len(picked) == k:
                break
        if not picked:
            return FewShotResult("", [])
        parts = [HEADER]
        for _, e in picked:
            ev = f"Evidence: {e.evidence.strip()}\n" if e.evidence.strip() else ""
            parts.append(f"Question: {e.question.strip()}\n{ev}SQL:\n```sql\n{e.sql.strip()}\n```")
        return FewShotResult("\n\n".join(parts),
                             [{"pool_idx": e.idx, "db_id": e.db_id, "score": round(s, 3)} for s, e in picked])


def load_fewshot(forbidden_dbs: Iterable[str], path: Path = POOL_PATH,
                 params: dict[str, Any] | None = None) -> FewShot:
    pool, sha = load_pool(path, forbidden_dbs)
    return FewShot(pool, sha, dict(params or PARAMS))

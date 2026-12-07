"""Schema retrieval (stage 3 T7, design D4): BM25 picks the tables shown in the prompt. A cost experiment,
not part of the cumulative chain (D18). English only for now: the word split is values.index.words; Chinese
questions (Olist) need jieba (Q3-2) and are out of scope here.

Per table, one document: the table name (counted `name_weight` times), its column names and the table and
column descriptions. Names are split at _ and camelCase. Query: question + evidence, English stopwords
removed. Selection:
    1. tables ranked by BM25; keep those scoring >= min_ratio x the best score, at most k;
    2. bridge: add any table that has foreign keys to two kept tables (a join path of length 2);
       parents: add every table a kept table references by foreign key (lookup / dimension tables);
    3. if nothing scores, or the database has at most `min_tables` tables, keep every table.
The guard's table allowlist is unchanged: retrieval only shortens the prompt.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

from data_agent.schema.catalog import Catalog, Table
from data_agent.values.index import words

VERSION = "retrieval-v1"
# chosen on smoke 50 only (D19; scripts/schema_retrieval_recall.py --grid): the setting with the highest
# coverage of gold tables (49/50) and, among those, the largest schema saving (13.7% of characters)
PARAMS: dict[str, Any] = {"k": 4, "min_ratio": 0.2, "bridge": True, "parents": True, "name_weight": 2,
                          "min_tables": 3,
                          "bm25_k1": 1.5, "bm25_b": 0.75}
STOPWORDS = frozenset("""a an and are as at be been by did do does for from had has have how i in is it its
of on or that the their them there these this those to was were what when where which who whom whose why
with list name give tell show please""".split())
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def split_name(name: str) -> str:
    return _CAMEL.sub(" ", name.replace("_", " ").replace('"', " "))


def terms(text: str) -> list[str]:
    return [w for w in words(split_name(text)) if w not in STOPWORDS]


def table_document(t: Table, name_weight: int) -> list[str]:
    parts = [t.name] * name_weight + [t.description]
    for c in t.columns:
        parts += [c.name, c.description]
    return terms(" ".join(p for p in parts if p))


@dataclass
class Retrieval:
    tables: list[str]                       # kept, in catalog order
    scores: dict[str, float]
    bridged: list[str] = field(default_factory=list)
    full: bool = False                      # every table kept (no saving)
    reason: str = ""

    def trace(self) -> dict[str, Any]:
        return {"tables": self.tables, "scores": {k: round(v, 3) for k, v in self.scores.items()},
                "bridged": self.bridged, "full": self.full, "reason": self.reason}


class SchemaRetriever:
    def __init__(self, catalog: Catalog, params: dict[str, Any] | None = None):
        self.catalog = catalog
        self.params = {**PARAMS, **(params or {})}
        names = list(catalog.tables)
        self._names = names
        self._tf = [Counter(table_document(catalog.tables[n], self.params["name_weight"])) for n in names]
        self._len = [sum(tf.values()) for tf in self._tf]
        self._avg = (sum(self._len) / len(self._len)) if self._len else 0.0
        df: Counter[str] = Counter()
        for tf in self._tf:
            df.update(tf.keys())
        n = len(names)
        self._idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def config(self) -> dict[str, Any]:
        return {"version": VERSION, "params": self.params}

    def scores(self, question: str, evidence: str = "") -> dict[str, float]:
        q = set(terms(f"{question} {evidence}"))
        k1, b = self.params["bm25_k1"], self.params["bm25_b"]
        out = {}
        for name, tf, ln in zip(self._names, self._tf, self._len):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += self._idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * ln / self._avg))
            out[name] = s
        return out

    def select(self, question: str, evidence: str = "") -> Retrieval:
        sc = self.scores(question, evidence)
        names = self._names
        if len(names) <= self.params["min_tables"]:
            return Retrieval(list(names), sc, full=True, reason="small database")
        best = max(sc.values(), default=0.0)
        if best <= 0:
            return Retrieval(list(names), sc, full=True, reason="no table matched")
        ranked = sorted(names, key=lambda n: (-sc[n], names.index(n)))
        keep = [n for n in ranked if sc[n] >= self.params["min_ratio"] * best][: self.params["k"]]
        bridged: list[str] = []
        if self.params["bridge"]:
            for n in names:
                if n in keep:
                    continue
                refs = {rt for _, rt, _ in self.catalog.tables[n].foreign_keys if rt in keep}
                if len(refs) >= 2:
                    bridged.append(n)
        if self.params["parents"]:
            for n in keep:
                for _, rt, _ in self.catalog.tables[n].foreign_keys:
                    if rt in self.catalog.tables and rt not in keep and rt not in bridged:
                        bridged.append(rt)
        kept = [n for n in names if n in keep or n in bridged]
        return Retrieval(kept, sc, bridged, full=len(kept) == len(names), reason="bm25")

    def subset(self, tables: list[str]) -> Catalog:
        """The catalog restricted to `tables`; foreign keys to tables left out are dropped."""
        keep = set(tables)
        sub = {n: replace(t, foreign_keys=[fk for fk in t.foreign_keys if fk[1] in keep])
               for n, t in self.catalog.tables.items() if n in keep}
        return replace(self.catalog, tables=sub)

    def schema_text(self, question: str, evidence: str = "") -> tuple[str, Retrieval]:
        r = self.select(question, evidence)
        return (self.catalog.render() if r.full else self.subset(r.tables).render()), r

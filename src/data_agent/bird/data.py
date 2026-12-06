"""BIRD mini-dev inputs, each checked against eval/bird/data_lock.json before use (task T2).

- questions: the 2026 revision (HF commit 5b256b5a), 500 items, ids 0-499 (decision S2-2);
- tables per db_id: from dev_tables.json (75 tables, each in exactly one database; bird_notes section 3);
- column descriptions: database_description/*.csv (52 UTF-8, 19 UTF-8 with BOM, 4 cp1252).
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from data_agent.bird.lock import BIRD_DIR, load_lock, verify

DEV_TABLES = "minidev_2024/MINIDEV/dev_tables.json"
DESCRIPTIONS = "minidev_2024/MINIDEV/dev_databases/{db}/database_description"
DIFFICULTIES = ("simple", "moderate", "challenging")
FIELDS = {"question_id", "db_id", "question", "evidence", "SQL", "difficulty"}


@dataclass(frozen=True)
class BirdItem:
    question_id: int
    db_id: str
    question: str
    evidence: str
    gold_sql: str
    difficulty: str

    @property
    def item_id(self) -> str:
        return str(self.question_id)


class DataError(ValueError):
    pass


def load_items(lock: dict[str, Any] | None = None, base: Path = BIRD_DIR) -> tuple[list[BirdItem], str]:
    """All 500 items in file order, and the questions file's sha256 (from the lock, verified)."""
    lock = lock or load_lock()
    rel = lock["questions"]
    path = verify(rel, lock=lock, base=base)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    tables = tables_by_db(lock, base)
    items: list[BirdItem] = []
    for i, r in enumerate(rows):
        if set(r) != FIELDS:
            raise DataError(f"row {i}: fields {sorted(r)} != {sorted(FIELDS)}")
        if r["question_id"] != i:
            raise DataError(f"row {i}: question_id {r['question_id']} (ids must be 0..n-1 in order)")
        if r["difficulty"] not in DIFFICULTIES:
            raise DataError(f"item {i}: difficulty {r['difficulty']!r}")
        if r["db_id"] not in tables:
            raise DataError(f"item {i}: unknown db_id {r['db_id']!r}")
        if not r["question"].strip() or not r["SQL"].strip():
            raise DataError(f"item {i}: empty question or SQL")
        items.append(BirdItem(r["question_id"], r["db_id"], r["question"], r["evidence"] or "", r["SQL"],
                              r["difficulty"]))
    return items, lock["files"][rel]["sha256"]


def tables_by_db(lock: dict[str, Any] | None = None, base: Path = BIRD_DIR) -> dict[str, tuple[str, ...]]:
    """db_id -> table names as they exist in PostgreSQL (lower case). Raises if a table is in two dbs."""
    lock = lock or load_lock()
    return _tables_by_db(str(verify(DEV_TABLES, lock=lock, base=base)))


@lru_cache(maxsize=4)
def _tables_by_db(path: str) -> dict[str, tuple[str, ...]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {d["db_id"]: tuple(t.lower() for t in d["table_names_original"]) for d in data}
    seen: dict[str, str] = {}
    for db, ts in out.items():
        for t in ts:
            if t in seen:
                raise DataError(f"table {t} in both {seen[t]} and {db}")
            seen[t] = db
    return out


def decode_csv(raw: bytes) -> tuple[str, str]:
    """(text, encoding): UTF-8 (BOM stripped) if it decodes, else cp1252 (bird_notes section 3.2)."""
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252"), "cp1252"


def _squash(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch not in " _")


def column_descriptions(db_id: str, lock: dict[str, Any] | None = None, base: Path = BIRD_DIR
                        ) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """table -> {original column name (stripped, lower case) -> description}, and table -> encoding.

    Description = "<column_name>: " when the readable column_name differs from both the original name and
    the description (ignoring case, spaces and underscores), then column_description, then value_description when present.
    Every CSV is verified against the lock.
    """
    lock = lock or load_lock()
    prefix = DESCRIPTIONS.format(db=db_id) + "/"
    out: dict[str, dict[str, str]] = {}
    encodings: dict[str, str] = {}
    for rel in sorted(r for r in lock["files"] if r.startswith(prefix) and r.endswith(".csv")):
        text, enc = decode_csv(verify(rel, lock=lock, base=base).read_bytes())
        table = Path(rel).stem.lower()
        encodings[table] = enc
        cols: dict[str, str] = {}
        for row in csv.DictReader(io.StringIO(text)):
            name = (row.get("original_column_name") or "").strip()
            if not name:
                continue
            readable = " ".join((row.get("column_name") or "").split())
            desc = " ".join((row.get("column_description") or "").split())
            value = " ".join((row.get("value_description") or "").split())
            if readable and _squash(readable) not in (_squash(name), _squash(desc)):
                desc = f"{readable}: {desc}" if desc else readable
            cols[name.lower()] = (desc + (f" (values: {value})" if value else "")).strip()
        out[table] = cols
    return out, encodings

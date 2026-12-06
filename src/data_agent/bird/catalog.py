"""Per-database BIRD catalog for the prompt (task T7; stage2_plan Q5, decision S2-5).

Generated once from the database (as bird_ro) plus the BIRD column descriptions, then cached locally in
data/bird/semantic/<db_id>.yaml (git-ignored: derived from CC BY-SA data, decision S2-5). Each file
records the inputs it came from; loading checks it against the current data lock and table list.

Per column: PostgreSQL type, description (database_description CSV, matched case-insensitively on the
stripped original column name), and up to 3 example values: the smallest distinct non-null values
(as text, ordered) among the first 1000 non-null rows, each cut to 60 characters. Identifiers are quoted
by the server's quote_ident (reserved words such as "order", mixed case, spaces), so the prompt shows
names exactly as the query must write them. Rendered as English CREATE TABLE text with -- comments.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import yaml
from psycopg import sql as pgsql

from data_agent.bird.data import column_descriptions
from data_agent.bird.lock import load_lock
from data_agent.bird.policy import BIRD_SCHEMA
from data_agent.config import PROJECT_ROOT
from data_agent.schema.catalog import Catalog, Column, Table, introspect

SEMANTIC_DIR = PROJECT_ROOT / "data" / "bird" / "semantic"
FORMAT = "bird-semantic-v1"
SAMPLES, SAMPLE_SCAN, SAMPLE_CHARS = 3, 1000, 60


@dataclass
class BirdColumn(Column):
    sql_name: str = ""
    samples: list[str] = field(default_factory=list)


@dataclass
class BirdTable(Table):
    sql_name: str = ""


@dataclass
class BirdCatalog(Catalog):
    db_id: str = ""

    def render(self) -> str:
        out: list[str] = []
        for t in self.tables.values():
            assert isinstance(t, BirdTable)
            cols = {c.name: c for c in t.columns}
            lines: list[str] = []
            for c in t.columns:
                assert isinstance(c, BirdColumn)
                note = c.description
                if c.samples:
                    ex = ", ".join(repr(v) for v in c.samples)
                    sep = " " if note.endswith((".", ")")) else ". "
                    note = f"{note}{sep}Examples: {ex}" if note else f"Examples: {ex}"
                lines.append((f"  {c.sql_name} {c.data_type}", f" -- {note}" if note else ""))
            if t.primary_key:
                lines.append((f"  PRIMARY KEY ({', '.join(_q(cols, k) for k in t.primary_key)})", ""))
            for col, rt, rc in t.foreign_keys:
                ref = self.tables.get(rt)
                rname = ref.sql_name if isinstance(ref, BirdTable) else rt
                rcol = _q({c.name: c for c in ref.columns}, rc) if ref else rc
                lines.append((f"  FOREIGN KEY ({_q(cols, col)}) REFERENCES {self.schema}.{rname} ({rcol})", ""))
            out.append(f"CREATE TABLE {self.schema}.{t.sql_name} (")
            # comma goes before the comment
            out += [code + ("," if i < len(lines) - 1 else "") + comment for i, (code, comment) in enumerate(lines)]
            out.append(");")
        return "\n".join(out)


def _q(cols: dict[str, Column], name: str) -> str:
    c = cols.get(name)
    return c.sql_name if isinstance(c, BirdColumn) and c.sql_name else name


def _quote(conn: psycopg.Connection, names: list[str]) -> dict[str, str]:
    rows = conn.execute("SELECT n, quote_ident(n) FROM unnest(%s::text[]) AS n", (names,)).fetchall()
    return dict(rows)


def _samples(conn: psycopg.Connection, table: str, column: str) -> list[str]:
    q = pgsql.SQL(
        "SELECT v FROM (SELECT DISTINCT {c}::text AS v FROM (SELECT {c} FROM {s}.{t} WHERE {c} IS NOT NULL "
        "LIMIT {n}) a) d ORDER BY v COLLATE \"C\" LIMIT {k}").format(
        c=pgsql.Identifier(column), s=pgsql.Identifier(BIRD_SCHEMA), t=pgsql.Identifier(table),
        n=pgsql.Literal(SAMPLE_SCAN), k=pgsql.Literal(SAMPLES))
    vals = [r[0] for r in conn.execute(q).fetchall()]
    return [" ".join(v.split())[:SAMPLE_CHARS] for v in vals]


def generate(conn: psycopg.Connection, db_id: str, tables: tuple[str, ...], lock: dict[str, Any] | None = None
             ) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """(YAML document, report). conn: bird_ro on database bird. Report: descriptions without a column,
    columns without a description."""
    lock = lock or load_lock()
    meta = introspect(conn, BIRD_SCHEMA)
    missing = [t for t in tables if t not in meta]
    if missing:
        raise ValueError(f"{db_id}: tables {missing} not in schema {BIRD_SCHEMA}")
    descs, encodings = column_descriptions(db_id, lock)
    names = sorted({n for t in tables for n in [t, *meta[t]["columns"]]})
    quoted = _quote(conn, names)
    report: dict[str, list[str]] = {"description_without_column": [], "column_without_description": []}
    doc_tables: dict[str, Any] = {}
    for t in tables:
        d = descs.get(t, {})
        cols = {}
        for c, typ in meta[t]["columns"].items():
            desc = d.get(c.strip().lower(), "")
            if not desc:
                report["column_without_description"].append(f"{t}.{c}")
            cols[c] = {"sql_name": quoted[c], "type": typ, "description": desc, "samples": _samples(conn, t, c)}
        lower = {c.strip().lower() for c in meta[t]["columns"]}
        report["description_without_column"] += [f"{t}.{k}" for k in sorted(d) if k not in lower]
        doc_tables[t] = {"sql_name": quoted[t], "columns": cols, "primary_key": meta[t]["pk"],
                         "foreign_keys": [list(fk) for fk in meta[t]["fk"]],
                         "description_encoding": encodings.get(t)}
    doc = {"format": FORMAT, "db_id": db_id, "schema": BIRD_SCHEMA,
           "source": {"questions_sha256": lock["files"][lock["questions"]]["sha256"],
                      "samples": f"{SAMPLES} smallest distinct of first {SAMPLE_SCAN} non-null, {SAMPLE_CHARS} chars"},
           "tables": doc_tables}
    return doc, report


def path_for(db_id: str, base: Path = SEMANTIC_DIR) -> Path:
    return base / f"{db_id}.yaml"


def write(doc: dict[str, Any], base: Path = SEMANTIC_DIR) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    p = path_for(doc["db_id"], base)
    p.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
    return p


def from_doc(doc: dict[str, Any], tables: tuple[str, ...]) -> BirdCatalog:
    if doc.get("format") != FORMAT:
        raise ValueError(f"semantic file format {doc.get('format')!r}, expected {FORMAT}")
    if list(doc["tables"]) != list(tables):
        raise ValueError(f"{doc['db_id']}: tables {list(doc['tables'])} != {list(tables)} (regenerate)")
    out: dict[str, Table] = {}
    for t, td in doc["tables"].items():
        cols: list[Column] = [BirdColumn(c, cd["description"], cd["type"], sql_name=cd["sql_name"],
                                         samples=list(cd["samples"])) for c, cd in td["columns"].items()]
        out[t] = BirdTable(t, "", cols, list(td["primary_key"]), [tuple(fk) for fk in td["foreign_keys"]],
                           sql_name=td["sql_name"])
    return BirdCatalog(schema=doc["schema"], tables=out, db_id=doc["db_id"])


def load(db_id: str, tables: tuple[str, ...], base: Path = SEMANTIC_DIR) -> BirdCatalog:
    p = path_for(db_id, base)
    if not p.exists():
        raise FileNotFoundError(f"{p} missing: run scripts/build_bird_semantic.py")
    return from_doc(yaml.safe_load(p.read_text(encoding="utf-8")), tables)

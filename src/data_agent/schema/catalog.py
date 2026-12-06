"""Schema catalog: semantic YAML (descriptions) + database introspection (types, keys).

Stage 1 puts the whole catalog into the prompt (no retrieval). The catalog is also the
source of the guard's table allowlist, so the LLM is only ever told about tables the
guard will accept.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import yaml

from data_agent.config import PROJECT_ROOT

DEFAULT_SEMANTIC = PROJECT_ROOT / "semantic" / "olist_tables.yaml"


@dataclass
class Column:
    name: str
    description: str = ""
    data_type: str | None = None


@dataclass
class Table:
    name: str
    description: str = ""
    columns: list[Column] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    foreign_keys: list[tuple[str, str, str]] = field(default_factory=list)  # (col, ref_table, ref_col)


@dataclass
class Catalog:
    schema: str
    tables: dict[str, Table]

    @property
    def table_names(self) -> set[str]:
        return set(self.tables)

    def render(self) -> str:
        """Compact schema text for the prompt."""
        out = []
        for t in self.tables.values():
            out.append(f"表 {self.schema}.{t.name}：{t.description}")
            for c in t.columns:
                typ = f" {c.data_type}" if c.data_type else ""
                out.append(f"  - {c.name}{typ}：{c.description}")
            if t.primary_key:
                out.append(f"  主键：({', '.join(t.primary_key)})")
            for col, rt, rc in t.foreign_keys:
                out.append(f"  外键：{col} -> {self.schema}.{rt}.{rc}")
        return "\n".join(out)


def load_semantic(path: Path = DEFAULT_SEMANTIC) -> Catalog:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    tables = {
        name: Table(name=name, description=t.get("description", ""),
                    columns=[Column(c, d or "") for c, d in (t.get("columns") or {}).items()])
        for name, t in data["tables"].items()
    }
    return Catalog(schema=data["schema"], tables=tables)


def introspect(conn: psycopg.Connection, schema: str) -> dict[str, dict]:
    """Columns (ordered, typed), primary keys and foreign keys of `schema`."""
    meta: dict[str, dict] = {}
    rows = conn.execute(
        """SELECT table_name, column_name, data_type
             FROM information_schema.columns
            WHERE table_schema = %s ORDER BY table_name, ordinal_position""", (schema,)).fetchall()
    for t, c, typ in rows:
        meta.setdefault(t, {"columns": {}, "pk": [], "fk": []})["columns"][c] = typ
    for t, cols in conn.execute(
        """SELECT r.relname, array_agg(a.attname ORDER BY k.ord)
             FROM pg_constraint c
             JOIN pg_class r ON r.oid = c.conrelid
             CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY k(attnum, ord)
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
            WHERE c.contype = 'p' AND c.connamespace = %s::regnamespace
            GROUP BY c.oid, r.relname""", (schema,)).fetchall():
        meta[t]["pk"] = list(cols)   # relname, not regclass::text (which quotes names such as "order")
    for t, col, rt, rc in conn.execute(
        """SELECT r.relname, a.attname, rf.relname, af.attname
             FROM pg_constraint c
             JOIN pg_class r  ON r.oid  = c.conrelid
             JOIN pg_class rf ON rf.oid = c.confrelid
             JOIN pg_attribute a  ON a.attrelid = c.conrelid  AND a.attnum  = c.conkey[1]
             JOIN pg_attribute af ON af.attrelid = c.confrelid AND af.attnum = c.confkey[1]
            WHERE c.contype = 'f' AND c.connamespace = %s::regnamespace
            ORDER BY 1, 2, 3, 4""", (schema,)).fetchall():
        meta[t]["fk"].append((col, rt, rc))
    return meta


def build_catalog(conn: psycopg.Connection, semantic_path: Path = DEFAULT_SEMANTIC) -> Catalog:
    """Semantic YAML enriched with live types and keys. Raises if they disagree."""
    cat = load_semantic(semantic_path)
    meta = introspect(conn, cat.schema)
    problems = diff_semantic(cat, meta)
    if problems:
        raise ValueError("semantic layer does not match database: " + "; ".join(problems))
    for t in cat.tables.values():
        m = meta[t.name]
        for c in t.columns:
            c.data_type = m["columns"][c.name]
        t.primary_key, t.foreign_keys = m["pk"], m["fk"]
    return cat


def diff_semantic(cat: Catalog, meta: dict[str, dict]) -> list[str]:
    problems = [f"table {t} missing in DB" for t in cat.tables if t not in meta]
    problems += [f"table {t} missing in YAML" for t in meta if t not in cat.tables]
    for name, t in cat.tables.items():
        if name not in meta:
            continue
        ycols = {c.name for c in t.columns}
        dcols = set(meta[name]["columns"])
        problems += [f"{name}.{c} missing in DB" for c in sorted(ycols - dcols)]
        problems += [f"{name}.{c} missing in YAML" for c in sorted(dcols - ycols)]
    return problems

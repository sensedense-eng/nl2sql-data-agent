"""BIRD column value indexes (configuration A+V): one git-ignored file per database, built by bird_ro.

The data fingerprint is the sha256 of the imported dump in the data lock, so an index built from other
data is refused at load time. Column names in the hint block are written exactly as the catalog quotes
them (BirdCatalog sql_name), the same text the schema block shows.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from data_agent.bird.catalog import BirdCatalog, BirdColumn, BirdTable
from data_agent.bird.lock import REAL_BIRD_DIR
from data_agent.values.index import ValueHints, load_index

VALUES_DIR = REAL_BIRD_DIR / "values"
ACCOUNT = "bird_ro"


def data_sha256(lock: dict[str, Any]) -> str:
    dumps = [v["sha256"] for k, v in sorted(lock["files"].items()) if k.startswith("import/")]
    if len(dumps) != 1:
        raise ValueError(f"expected one import/ dump in the data lock, found {len(dumps)}")
    return dumps[0]


def path_for(db_id: str, base: Path = VALUES_DIR) -> Path:
    return base / f"{db_id}.json.gz"


def quoter(catalog: BirdCatalog):  # type: ignore[no-untyped-def]
    def quote(table: str, column: str | None) -> str:
        t = catalog.tables.get(table)
        if not isinstance(t, BirdTable):
            return table
        if column is None:
            return t.sql_name or table
        c = next((c for c in t.columns if c.name == column), None)
        return c.sql_name if isinstance(c, BirdColumn) and c.sql_name else column
    return quote


def load_hints(db_id: str, catalog: BirdCatalog, lock: dict[str, Any], base: Path = VALUES_DIR) -> ValueHints:
    index = load_index(path_for(db_id, base), db=db_id, data_sha256=data_sha256(lock), accounts={ACCOUNT})
    extra = set(index.header["tables"]) - set(catalog.tables)
    if extra:
        raise ValueError(f"{db_id}: value index covers tables outside the catalog: {sorted(extra)}")
    return ValueHints(index, quote=quoter(catalog))

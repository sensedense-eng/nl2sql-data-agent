"""Olist column value index, option (b) of docs/value_hints_design.md section 3.2 (decision S3-3).

Only tables without row-level security are indexed (values.build reads pg_class.relrowsecurity), so the
index holds only data every role can already see and one file serves all roles. It is built by an agent
account (never olist_owner, a superuser or a BYPASSRLS account; values.build refuses those) and loaded
only if its header says so.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from data_agent.config import APP_ROLES, PROJECT_ROOT
from data_agent.values.index import ValueHints, load_index

RAW_DIR = PROJECT_ROOT / "data" / "raw"
INDEX_PATH = PROJECT_ROOT / "data" / "values" / "olist.json.gz"
DB = "olist"
SCHEMA = "olist"
BUILD_ROLE = "sp"     # any agent role gives the same index under (b); sp is the narrowest


def data_sha256(raw_dir: Path = RAW_DIR) -> str:
    """sha256 over (name, sha256) of every source CSV: the Olist data the database was loaded from."""
    h = hashlib.sha256()
    for p in sorted(raw_dir.glob("*.csv")):
        f = hashlib.sha256(p.read_bytes()).hexdigest()
        h.update(f"{p.name} {f}\n".encode())
    return h.hexdigest()


def load_hints(path: Path = INDEX_PATH, raw_dir: Path = RAW_DIR) -> ValueHints:
    return ValueHints(load_index(path, db=DB, data_sha256=data_sha256(raw_dir), accounts=set(APP_ROLES.values())))

"""Golden question items (draft and signed) and the guard policy used to check them; shared by tests."""
from __future__ import annotations

from pathlib import Path

import yaml

from data_agent.schema.catalog import load_semantic
from data_agent.sql.guard import GuardPolicy

ROOT = Path(__file__).resolve().parents[1]
FILES = [p for p in (ROOT / "eval" / "olist_golden_draft.yaml", ROOT / "eval" / "olist_golden.yaml") if p.exists()]
ITEMS = [it for f in FILES for it in yaml.safe_load(f.read_text(encoding="utf-8"))["items"]]
CAT = load_semantic()
POLICY = GuardPolicy(allowed_schema=CAT.schema, allowed_tables=frozenset(CAT.table_names))

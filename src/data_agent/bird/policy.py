"""BIRD evaluation settings and the guard policy per item (task T4).

The guard's rules are unchanged (decision: only the BIRD policy is BIRD-specific). Per item:
- schema: bird (the import renamed public -> bird, decision S2-4);
- tables: only those of the item's db_id (75 tables in one schema; each belongs to one database);
- LIMIT: added / capped at 100000 in evaluation mode (design section 3.3);
- G11 complexity limits: the guard's defaults except max_joins = 12 (Olist keeps 8; decision S2-15).
Execution: bird_ro, database bird, SET LOCAL search_path = bird, statement_timeout 30 s per statement.
"""
from __future__ import annotations

from data_agent.sql.guard import GuardPolicy

BIRD_SCHEMA = "bird"
EVAL_LIMIT = 100_000
TIMEOUT_MS = 30_000          # per statement; official: 30 s for pred + gold together (decision S2-10)
GOLD_MAX_ROWS = 10_000_000   # gold is never truncated in practice (decision S2-11); checked per item
MAX_JOINS = 12               # one gold has 9 joins (item 230); decision S2-15


def bird_policy(db_id: str, tables_by_db: dict[str, tuple[str, ...]]) -> GuardPolicy:
    tables = tables_by_db.get(db_id)
    if not tables:
        raise KeyError(f"unknown db_id {db_id!r}")
    return GuardPolicy(allowed_schema=BIRD_SCHEMA, allowed_tables=frozenset(tables),
                       default_limit=EVAL_LIMIT, max_limit=EVAL_LIMIT, max_joins=MAX_JOINS)

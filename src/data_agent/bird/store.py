"""meta.eval_run / meta.eval_item storage for BIRD runs (as meta_rw), one item per transaction."""
from __future__ import annotations

import uuid
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from data_agent.config import Settings
from data_agent.evaluation.security import _git, _meta

COLUMNS = ("item_id", "db_id", "difficulty", "question", "gold_sql", "pred_sql", "gold_status", "pred_status",
           "correct", "truncated", "blocked_by", "rule_id", "attempts", "latency_ms", "tokens", "run_id", "detail")


class MetaStore:
    def __init__(self, settings: Settings):
        self._conn: psycopg.Connection = _meta(settings)
        self._conn.autocommit = True

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "MetaStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def start(self, kind: str, mode: str, config_name: str, config: dict[str, Any], subset_spec: dict[str, Any],
              dataset: str, sha: str, n_total: int) -> uuid.UUID:
        rid = uuid.uuid4()
        commit, dirty = _git()
        self._conn.execute(
            """INSERT INTO meta.eval_run (eval_run_id, kind, dataset, dataset_sha256, subset_spec, config_name,
                   config, repeat_index, git_commit, git_dirty, llm_model, temperature, n_total)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s, %s, %s)""",
            (rid, kind, dataset, sha, Jsonb(subset_spec), config_name, Jsonb({**config, "mode": mode}), commit,
             dirty, config.get("llm_model"), config.get("temperature"), n_total))
        return rid

    def config(self, eval_run_id: uuid.UUID) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT config FROM meta.eval_run WHERE eval_run_id = %s", (eval_run_id,)).fetchone()
        return row[0] if row else None

    def kind(self, eval_run_id: uuid.UUID) -> str | None:
        row = self._conn.execute("SELECT kind FROM meta.eval_run WHERE eval_run_id = %s", (eval_run_id,)).fetchone()
        return row[0] if row else None

    def done(self, eval_run_id: uuid.UUID) -> list[dict[str, Any]]:
        cur = self._conn.execute(f"SELECT {', '.join(COLUMNS)} FROM meta.eval_item WHERE eval_run_id = %s",
                                 (eval_run_id,))
        return [dict(zip(COLUMNS, row)) for row in cur.fetchall()]

    def write(self, eval_run_id: uuid.UUID, record: dict[str, Any]) -> None:
        values = [Jsonb(record[c]) if c == "detail" else record[c] for c in COLUMNS]
        self._conn.execute(
            f"INSERT INTO meta.eval_item (eval_run_id, {', '.join(COLUMNS)}) "
            f"VALUES (%s, {', '.join(['%s'] * len(COLUMNS))})", (eval_run_id, *values))

    def finish(self, eval_run_id: uuid.UUID, metric: dict[str, Any], usage: dict[str, Any] | None = None) -> None:
        self._conn.execute("UPDATE meta.eval_run SET n_correct = %s, metric = %s, usage = COALESCE(%s, usage) "
                           "WHERE eval_run_id = %s",
                           (metric["correct"], Jsonb(metric), Jsonb(usage) if usage is not None else None,
                            eval_run_id))

    def correct_map(self, eval_run_id: uuid.UUID) -> dict[str, bool]:
        """Refuses a run marked invalid (metric.invalid, e.g. stage2_plan S2-18): never compared or reported."""
        row = self._conn.execute("SELECT metric->>'invalid' FROM meta.eval_run WHERE eval_run_id = %s",
                                 (eval_run_id,)).fetchone()
        if row and row[0]:
            raise ValueError(f"eval_run {eval_run_id} is marked invalid: {row[0]}")
        return {i: bool(c) for i, c in self._conn.execute(
            "SELECT item_id, correct FROM meta.eval_item WHERE eval_run_id = %s", (eval_run_id,)).fetchall()}

    def types_only(self, eval_run_id: uuid.UUID) -> set[str]:
        """Items scored wrong only because of value types: ex_official fails, ex_set (types normalised) holds,
        e.g. float vs Decimal for the same number."""
        return {i for (i,) in self._conn.execute(
            "SELECT item_id FROM meta.eval_item WHERE eval_run_id = %s AND NOT correct "
            "AND (detail->>'ex_set')::boolean", (eval_run_id,)).fetchall()}

    def git(self, eval_run_id: uuid.UUID) -> tuple[str | None, bool | None]:
        row = self._conn.execute("SELECT git_commit, git_dirty FROM meta.eval_run WHERE eval_run_id = %s",
                                 (eval_run_id,)).fetchone()
        if row is None:
            raise KeyError(f"no eval_run {eval_run_id}")
        return row[0], row[1]

    def label(self, eval_run_id: uuid.UUID) -> str:
        row = self._conn.execute("SELECT config_name, config->>'llm_model', config->>'thinking' FROM meta.eval_run "
                                 "WHERE eval_run_id = %s", (eval_run_id,)).fetchone()
        if row is None:
            raise KeyError(f"no eval_run {eval_run_id}")
        name, model, thinking = row
        return " ".join(x for x in (name, model, thinking) if x) + f" [{str(eval_run_id)[:8]}]"

    def usage(self, eval_run_id: uuid.UUID) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT usage FROM meta.eval_run WHERE eval_run_id = %s", (eval_run_id,)).fetchone()
        return row[0] if row else None

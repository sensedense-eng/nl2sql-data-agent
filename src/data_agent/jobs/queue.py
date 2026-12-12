"""Async job queue in PostgreSQL (design D5, §4 stage 6; done in stage 4): meta.job + FOR UPDATE SKIP LOCKED.

    queued --claim--> running --finish--> done        (the pipeline ran; its own status is in result)
                              --fail----> failed      (worker exception: error is a fixed code, never a message)
           --cancel-> cancelled
    running --cancel--> cancel_requested; the worker sees it within CANCEL_POLL_S, cancels the database query
                        and starts no further step (S4-21); finish then records cancelled and drops any result
    running, lease expired --claim--> running again (attempts + 1); past max_attempts -> failed 'worker_lost'

A worker only writes a job it still holds (locked_by and status running): a worker that lost its lease and
comes back late changes nothing. Jobs carry the caller's role and source; get/cancel see only matching jobs.
Only natural-language questions are queued (payload {"question": ...}), as for POST /query.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from psycopg.types.json import Jsonb

from data_agent.config import Settings

DEFAULT_LEASE_S = 300
DEFAULT_MAX_QUEUED = 20
FINAL = ("done", "failed", "cancelled")
VIEW = ("job_id", "status", "attempts", "enqueued_at", "started_at", "finished_at", "http_status", "result", "error")


@dataclass
class Job:
    job_id: uuid.UUID
    role: str
    source: str
    question: str
    attempts: int


class JobQueue:
    def __init__(self, settings: Settings, *, queue: str = "default"):
        from psycopg_pool import ConnectionPool
        self.queue = queue
        self.lease_s = int(settings.service_value("JOB_LEASE_S", DEFAULT_LEASE_S))
        self.max_queued = int(settings.service_value("JOB_MAX_QUEUED", DEFAULT_MAX_QUEUED))
        self._pool = ConnectionPool(
            kwargs=dict(host=settings.pg_host, port=settings.pg_port, dbname="agent_meta", user="meta_rw",
                        password=settings.password("meta_rw").get(), connect_timeout=5, autocommit=True),
            min_size=0, max_size=4, open=True, timeout=10, name=f"jobs-{queue}")

    def close(self) -> None:
        self._pool.close()

    # ------------------------------------------------------------------ API side
    def enqueue(self, role: str, source: str, question: str) -> uuid.UUID | None:
        """New queued job, or None when this role already has max_queued jobs waiting."""
        job_id = uuid.uuid4()
        with self._pool.connection() as conn:
            row = conn.execute(
                """INSERT INTO meta.job (job_id, status, payload, role, source, queue)
                   SELECT %(id)s, 'queued', %(payload)s, %(role)s, %(source)s, %(queue)s
                   WHERE (SELECT count(*) FROM meta.job
                          WHERE queue = %(queue)s AND role = %(role)s AND status = 'queued') < %(max)s
                   RETURNING job_id""",
                {"id": job_id, "payload": Jsonb({"question": question}), "role": role, "source": source,
                 "queue": self.queue, "max": self.max_queued}).fetchone()
        return job_id if row else None

    def get(self, job_id: uuid.UUID, role: str, source: str) -> dict[str, Any] | None:
        with self._pool.connection() as conn:
            row = conn.execute(f"SELECT {', '.join(VIEW)} FROM meta.job WHERE job_id = %s AND role = %s "
                               "AND source = %s AND queue = %s", (job_id, role, source, self.queue)).fetchone()
        return dict(zip(VIEW, row)) if row else None

    def cancel(self, job_id: uuid.UUID, role: str, source: str) -> str | None:
        """New status ('cancelled', or 'running' with the cancel requested), the final status unchanged,
        or None when the caller cannot see the job."""
        with self._pool.connection() as conn:
            row = conn.execute(
                """UPDATE meta.job SET
                       status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
                       finished_at = CASE WHEN status = 'queued' THEN now() ELSE finished_at END,
                       cancel_requested = cancel_requested OR status IN ('queued', 'running')
                   WHERE job_id = %s AND role = %s AND source = %s AND queue = %s RETURNING status""",
                (job_id, role, source, self.queue)).fetchone()
        return row[0] if row else None

    # ------------------------------------------------------------------ worker side
    def claim(self, worker_id: str) -> Job | None:
        """Take the oldest queued job, or a running one whose lease ran out; SKIP LOCKED lets workers share."""
        with self._pool.connection() as conn:
            conn.execute(   # leases that ran out on their last attempt, or on a cancelled job: close them
                """UPDATE meta.job SET status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'failed' END,
                       error = CASE WHEN cancel_requested THEN NULL ELSE 'worker_lost' END,
                       finished_at = now(), locked_by = NULL
                   WHERE queue = %s AND status = 'running' AND lease_until < now()
                     AND (attempts >= max_attempts OR cancel_requested)""", (self.queue,))
            row = conn.execute(
                """UPDATE meta.job j SET status = 'running', attempts = j.attempts + 1, locked_by = %(w)s,
                       started_at = now(), lease_until = now() + make_interval(secs => %(lease)s)
                   WHERE j.job_id = (
                       SELECT job_id FROM meta.job
                       WHERE queue = %(q)s AND (status = 'queued'
                             OR (status = 'running' AND lease_until < now() AND attempts < max_attempts
                                 AND NOT cancel_requested))
                       ORDER BY enqueued_at, job_id
                       FOR UPDATE SKIP LOCKED LIMIT 1)
                   RETURNING j.job_id, j.role, j.source, j.payload, j.attempts""",
                {"w": worker_id, "lease": self.lease_s, "q": self.queue}).fetchone()
        if row is None:
            return None
        return Job(row[0], row[1], row[2], row[3]["question"], row[4])

    def cancel_requested(self, job: Job) -> bool:
        with self._pool.connection() as conn:
            row = conn.execute("SELECT cancel_requested FROM meta.job WHERE job_id = %s", (job.job_id,)).fetchone()
        return bool(row and row[0])

    def finish(self, job: Job, worker_id: str, http_status: int, body: dict[str, Any]) -> bool:
        run_id = body.get("run_id")
        with self._pool.connection() as conn:
            cur = conn.execute(
                """UPDATE meta.job SET
                       status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'done' END,
                       result = CASE WHEN cancel_requested THEN NULL ELSE %s END,
                       http_status = CASE WHEN cancel_requested THEN NULL ELSE %s END,
                       run_id = (SELECT run_id FROM meta.query_run WHERE run_id = %s),
                       finished_at = now(), locked_by = NULL, lease_until = NULL
                   WHERE job_id = %s AND locked_by = %s AND status = 'running'""",
                (Jsonb(body), http_status, uuid.UUID(run_id) if run_id else None, job.job_id, worker_id))
            return cur.rowcount == 1

    def fail(self, job: Job, worker_id: str, code: str = "internal") -> bool:
        with self._pool.connection() as conn:
            cur = conn.execute(
                """UPDATE meta.job SET status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'failed' END,
                       error = %s, finished_at = now(), locked_by = NULL, lease_until = NULL
                   WHERE job_id = %s AND locked_by = %s AND status = 'running'""", (code, job.job_id, worker_id))
            return cur.rowcount == 1

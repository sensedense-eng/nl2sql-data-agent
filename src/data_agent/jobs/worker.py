"""Job worker: python -m data_agent.jobs.worker   (one process; run several for more throughput)

Claims jobs with SKIP LOCKED, answers them with the same Service (pipeline, guard, read-only executor, cache)
as POST /query, and stores the same response body. Runs are recorded with source 'api' because a job is an API
request: GET /runs/{id} and the service budget treat both alike.
While a job runs, a watcher thread looks for its cancellation and stops the query in the database (db.cancel).
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from data_agent.db.cancel import CancelToken
from data_agent.jobs.queue import Job, JobQueue
from data_agent.service.api import query_response
from data_agent.service.core import Service

log = logging.getLogger("data_agent.jobs.worker")
CANCEL_POLL_S = 0.5


class Worker:
    def __init__(self, service: Service, queue: JobQueue, *, worker_id: str | None = None):
        self.service, self.queue = service, queue
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.stop = threading.Event()

    def handle(self, job: Job) -> bool:
        if self.service.llm is None:
            return self.queue.fail(job, self.worker_id, "llm_unavailable")
        t0 = time.perf_counter()
        try:
            with self._watch(job) as cancel:
                r = self.service.ask(job.question, job.role, cancel=cancel)
            code, body = query_response(r, int((time.perf_counter() - t0) * 1000))
        except Exception:  # noqa: BLE001 - the job fails with a fixed code; details stay in the log
            log.exception("job %s failed", job.job_id)
            return self.queue.fail(job, self.worker_id, "internal")
        return self.queue.finish(job, self.worker_id, code, body)

    @contextmanager
    def _watch(self, job: Job) -> Iterator[CancelToken]:
        """A token that is cancelled when the job's cancellation is requested. Repeated until the block ends,
        because a cancel request sent between two statements has no effect."""
        token, done = CancelToken(), threading.Event()

        def watch() -> None:
            while not done.wait(CANCEL_POLL_S):
                try:
                    if token.cancelled or self.queue.cancel_requested(job):
                        token.cancel()
                except Exception as e:  # noqa: BLE001 - meta unreachable for a moment: try again
                    log.warning("job %s: cancellation check failed: %s", job.job_id, type(e).__name__)

        t = threading.Thread(target=watch, name=f"cancel-{job.job_id}", daemon=True)
        t.start()
        try:
            yield token
        finally:
            done.set()
            t.join(timeout=10)

    def run_once(self) -> bool:
        """Handle one job; False when there was none."""
        job = self.queue.claim(self.worker_id)
        if job is None:
            return False
        if job.role not in self.service.pipelines:
            self.queue.fail(job, self.worker_id, "role_not_served")
            return True
        self.handle(job)
        return True

    def run_forever(self, poll_s: float = 1.0, max_backoff_s: float = 30.0) -> None:
        """Until stopped. An error (meta database restarting, a job result it refuses) is logged and retried with
        a growing pause instead of ending the process (review R4): a job claimed before the error is picked up
        again when its lease runs out."""
        backoff = poll_s
        while not self.stop.is_set():
            try:
                worked = self.run_once()
            except Exception:  # noqa: BLE001 - keep serving; details stay in the log
                log.exception("worker %s: error, retrying in %.1fs", self.worker_id, backoff)
                self.stop.wait(backoff)
                backoff = min(backoff * 2, max_backoff_s)
                continue
            backoff = poll_s
            if not worked:
                self.stop.wait(poll_s)


def main() -> int:
    from data_agent.config import load_settings
    from data_agent.service.core import service_llm_or_none
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    service = Service(settings, source="api", llm=service_llm_or_none(settings), cache=True)
    queue = JobQueue(settings)
    worker = Worker(service, queue)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: worker.stop.set())
    log.info("worker %s started (lease %ss)", worker.worker_id, queue.lease_s)
    try:
        worker.run_forever(float(settings.service_value("JOB_POLL_S", "1")))
    finally:
        queue.close()
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Job worker: python -m data_agent.jobs.worker   (one process; run several for more throughput)

Claims jobs with SKIP LOCKED, answers them with the same Service (pipeline, guard, read-only executor, cache)
as POST /query, and stores the same response body. Runs are recorded with source 'api' because a job is an API
request: GET /runs/{id} and the service budget treat both alike.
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

from data_agent.jobs.queue import Job, JobQueue
from data_agent.service.api import query_response
from data_agent.service.core import Service

log = logging.getLogger("data_agent.jobs.worker")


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
            r = self.service.ask(job.question, job.role)
            code, body = query_response(r, int((time.perf_counter() - t0) * 1000))
        except Exception:  # noqa: BLE001 - the job fails with a fixed code; details stay in the log
            log.exception("job %s failed", job.job_id)
            return self.queue.fail(job, self.worker_id, "internal")
        return self.queue.finish(job, self.worker_id, code, body)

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

    def run_forever(self, poll_s: float = 1.0) -> None:
        while not self.stop.is_set():
            if not self.run_once():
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

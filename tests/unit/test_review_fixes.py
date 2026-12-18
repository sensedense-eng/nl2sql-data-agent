"""Regression tests for docs/review_fixes.md (R1-R4). No database, no model: fakes only."""
from __future__ import annotations

import dataclasses
import decimal
import json
import threading
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from data_agent.config import Secret, load_settings
from data_agent.service.api import create_app, jsonable

TOKEN = "t" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}


def settings(**service: str):
    return dataclasses.replace(load_settings(), api_tokens={"hq": Secret(TOKEN)},
                               service={"API_RATE_PER_MIN": "0", **service})


# ---------------------------------------------------------------- R1: request deadline cancels the work
class SlowService:
    """ask() runs until its token is cancelled, or 3 s."""
    llm = object()
    pipelines = {"hq": None}

    def __init__(self):
        self.lock = threading.Lock()
        self.started: list[float] = []
        self.ended_by_cancel = 0

    def ask(self, question, role, cancel=None):
        with self.lock:
            self.started.append(time.monotonic())
        t0 = time.monotonic()
        while time.monotonic() - t0 < 3:
            if cancel is not None and cancel.cancelled:
                with self.lock:
                    self.ended_by_cancel += 1
                raise RuntimeError("cancelled")      # what the pipeline does is not under test here
            time.sleep(0.02)
        raise RuntimeError("ran to the end")


def test_deadline_cancels_running_work():
    svc = SlowService()
    with TestClient(create_app(svc, settings=settings(API_TIMEOUT_S="0.5"), queue=object())) as c:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(12) as ex:
            codes = list(ex.map(lambda i: c.post("/query", json={"question": f"q{i}"}, headers=AUTH).status_code,
                                range(12)))
        assert codes == [504] * 12
        time.sleep(1.5)
    # Every request that started was told to stop, instead of running for its full 3 s. How many start is not
    # fixed: a cancelled job frees its thread at once, and a queued request whose own deadline has not passed
    # yet may then start (and is cancelled at its own deadline).
    assert svc.started
    assert svc.ended_by_cancel == len(svc.started)


class BlockingService:
    """ask() ignores cancellation and blocks until released, so all 8 query threads stay busy."""
    llm = object()
    pipelines = {"hq": None}

    def __init__(self):
        self.lock = threading.Lock()
        self.release = threading.Event()
        self.questions: list[str] = []

    def ask(self, question, role, cancel=None):
        with self.lock:
            self.questions.append(question)
        self.release.wait(10)
        raise RuntimeError("released")


def test_request_still_queued_at_its_deadline_never_starts():
    svc = BlockingService()
    with TestClient(create_app(svc, settings=settings(API_TIMEOUT_S="0.5"), queue=object())) as c:
        busy = [threading.Thread(target=c.post, args=("/query",),
                                 kwargs={"json": {"question": f"busy{i}"}, "headers": AUTH}) for i in range(8)]
        for t in busy:
            t.start()
        t0 = time.monotonic()
        while len(svc.questions) < 8 and time.monotonic() - t0 < 5:
            time.sleep(0.01)
        assert len(svc.questions) == 8
        # all 8 threads are held, so this one waits in the queue until its deadline
        assert c.post("/query", json={"question": "queued"}, headers=AUTH).status_code == 504
        svc.release.set()
        for t in busy:
            t.join(5)
        time.sleep(0.3)
    assert "queued" not in svc.questions
    assert len(svc.questions) == 8


# ---------------------------------------------------------------- R2: body limit holds without Content-Length
class NoCallService:
    llm = object()
    pipelines = {"hq": None}

    def ask(self, *a, **kw):
        raise AssertionError("must not be reached")


def _chunks(n_bytes: int):
    yield b'{"question":"'
    left = n_bytes
    while left > 0:
        step = min(left, 64 * 1024)
        yield b"x" * step
        left -= step
    yield b'"}'


@pytest.mark.parametrize("headers", [AUTH, {}], ids=["with_token", "without_token"])
def test_chunked_body_is_refused_before_it_is_read(headers):
    with TestClient(create_app(NoCallService(), settings=settings(), queue=object())) as c:
        r = c.post("/query", content=_chunks(2 * 1024 * 1024),
                   headers={**headers, "Content-Type": "application/json"})
    assert r.status_code in (411, 413)
    assert r.json()["status"] == "invalid"


def test_small_bodies_with_content_length_still_work():
    class NoModel:
        llm = None
        pipelines = {"hq": None}
    with TestClient(create_app(NoModel(), settings=settings(), queue=object())) as c:
        r = c.post("/query", json={"question": "订单数"}, headers=AUTH)
    assert r.status_code == 503      # reached the endpoint: no model configured


# ---------------------------------------------------------------- R3: values JSON cannot carry
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), decimal.Decimal("NaN"),
                                   decimal.Decimal("Infinity"), decimal.Decimal("-Infinity")])
def test_non_finite_numbers_become_null(value):
    assert jsonable(value) is None


def test_arrays_are_converted_element_by_element():
    out = jsonable([decimal.Decimal("1.5"), decimal.Decimal("NaN"), [float("inf"), 2]])
    assert out == [1.5, None, [None, 2]]
    json.dumps(out, allow_nan=False)


def test_query_with_nan_and_decimal_arrays_returns_200():
    from data_agent.agent.pipeline import OK, RunResult
    from data_agent.db.executor import ExecResult
    import uuid

    class NanService:
        llm = object()
        pipelines = {"hq": None}

        def ask(self, question, role, cancel=None):
            ex = ExecResult(True, columns=["x", "arr"],
                            rows=[(decimal.Decimal("NaN"), [decimal.Decimal("2.5"), float("inf")])])
            return RunResult(run_id=uuid.uuid4(), role=role, status=OK, execution=ex)

    with TestClient(create_app(NanService(), settings=settings(), queue=object())) as c:
        r = c.post("/query", json={"question": "q"}, headers=AUTH)
    assert r.status_code == 200
    assert r.json()["rows"] == [[None, [2.5, None]]]


# ---------------------------------------------------------------- R4: the worker survives meta errors
class FlakyQueue:
    def __init__(self, worker_box):
        self.calls = 0
        self.box = worker_box

    def claim(self, worker_id):
        self.calls += 1
        if self.calls <= 2:
            raise psycopg.OperationalError("meta database restarting")
        if self.calls == 3:
            raise RuntimeError("anything else")
        self.box[0].stop.set()
        return None


def test_worker_keeps_running_after_meta_errors():
    from data_agent.jobs.worker import Worker

    class Svc:
        llm = object()
        pipelines = {"hq": None}

    box: list = [None]
    q = FlakyQueue(box)
    w = Worker(Svc(), q, worker_id="test")       # type: ignore[arg-type]
    box[0] = w
    done = threading.Event()
    errors: list[BaseException] = []

    def run():
        try:
            w.run_forever(poll_s=0.01, max_backoff_s=0.05)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
        finally:
            done.set()

    threading.Thread(target=run, daemon=True).start()
    assert done.wait(5), "worker did not stop"
    assert errors == []
    assert q.calls == 4


def test_worker_survives_a_failing_finish():
    from data_agent.jobs.queue import Job
    from data_agent.jobs.worker import Worker
    import uuid

    class Svc:
        llm = object()
        pipelines = {"hq": None}

        def ask(self, question, role, cancel=None):
            raise RuntimeError("pipeline failed")

    class Q:
        def __init__(self):
            self.claims = 0

        def claim(self, worker_id):
            self.claims += 1
            if self.claims == 1:
                return Job(uuid.uuid4(), "hq", "api", "q", 1)
            w.stop.set()
            return None

        def cancel_requested(self, job):
            return False

        def fail(self, job, worker_id, code="internal"):
            raise psycopg.OperationalError("meta down while recording the failure")

    q = Q()
    w = Worker(Svc(), q, worker_id="test")       # type: ignore[arg-type]
    w.run_forever(poll_s=0.01, max_backoff_s=0.05)
    assert q.claims == 2

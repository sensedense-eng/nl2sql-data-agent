"""Cancelling a running request from another thread (S4-21).

The worker passes a CancelToken to Pipeline.ask; a watcher thread calls cancel() when the job's cancellation is
requested. The executor registers the running statement, so cancel() sends PostgreSQL a cancel request for exactly that
statement's connection, and the pipeline starts no further model call or query.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterator


class CancelToken:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._action: Callable[[], Any] | None = None
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        """Safe to repeat. A caller should repeat it until the request has ended: a cancel request that arrives
        just before the statement starts has no effect in PostgreSQL."""
        self._cancelled = True
        with self._lock:
            if self._action is not None:
                self._action()

    @contextmanager
    def running(self, action: Callable[[], Any]) -> Iterator[None]:
        """While the block runs, cancel() calls `action`. Leaving the block waits for an action in progress, so a
        cancel request can never hit the next query on a connection that went back to the pool."""
        with self._lock:
            self._action = action
        try:
            yield
        finally:
            with self._lock:
                self._action = None

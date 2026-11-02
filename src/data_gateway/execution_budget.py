"""Cooperative request budget shared by nested provider calls and native reads.

Blocking adapters must also set native timeouts. Threads are never abandoned;
this module cannot forcibly interrupt an arbitrary blocking external driver.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import math
import threading
import time

from .measurement import SourceError

_current = ContextVar('gateway_execution_budget', default=None)


@dataclass
class ExecutionBudget:
    deadline: float
    cancelled: threading.Event
    cancellation_probe: object = None

    def cancel(self):
        self.cancelled.set()


@contextmanager
def request_budget(seconds, *, cancellation_probe=None):
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('Execution budget must be finite and positive')
    parent = _current.get()
    budget = ExecutionBudget(
        min(time.monotonic() + seconds, parent.deadline if parent else math.inf),
        parent.cancelled if parent else threading.Event(),
        cancellation_probe or (parent.cancellation_probe if parent else None))
    token = _current.set(budget)
    try:
        yield budget
    finally:
        _current.reset(token)


def checkpoint():
    budget = _current.get()
    if budget is None:
        return
    if budget.cancellation_probe:
        budget.cancellation_probe(budget)
    if budget.cancelled.is_set():
        raise SourceError('request_cancelled', 'Request cancelled; no further source calls will be started')
    if time.monotonic() >= budget.deadline:
        raise SourceError('query_timeout', 'Request time budget exhausted; narrow the requested range')


def remaining_timeout(default):
    checkpoint()
    budget = _current.get()
    if budget is None:
        return default
    remaining = budget.deadline - time.monotonic()
    if remaining <= 0:
        raise SourceError('query_timeout', 'Request time budget exhausted')
    return min(default, remaining)


def stop_requested():
    """SQLite callback must return an integer, not raise a Python exception."""
    try:
        checkpoint()
        return False
    except SourceError:
        return True


async def run_with_budget(function, seconds, limiter):
    import anyio
    cancelled_class = anyio.get_cancelled_exc_class()

    def probe(budget):
        try:
            anyio.from_thread.check_cancelled()
        except cancelled_class:
            budget.cancel()
        except RuntimeError:
            pass  # outside an AnyIO worker thread

    queued_at = time.monotonic()
    worker_started_at = None

    def invoke():
        nonlocal worker_started_at
        worker_started_at = time.monotonic()
        checkpoint()
        response = function()
        checkpoint()
        return response

    # Start before capacity acquisition so queueing consumes the same budget.
    from .diagnostics import span
    with span('execution.budget') as details:
        details['worker_started'] = False
        with request_budget(seconds, cancellation_probe=probe) as budget:
            details['budget_ms'] = round(max(0, budget.deadline - queued_at) * 1000, 3)
            try:
                try:
                    with anyio.fail_after(remaining_timeout(seconds)):
                        return await anyio.to_thread.run_sync(invoke, limiter=limiter)
                except TimeoutError as exc:
                    raise SourceError('query_timeout', 'Request time budget exhausted during execution or capacity wait') from exc
                except SourceError:
                    # Preserve protocol cancellation, holding capacity until cleanup.
                    await anyio.lowlevel.checkpoint()
                    raise
            finally:
                now = time.monotonic()
                details['worker_started'] = worker_started_at is not None
                details['queue_wait_ms'] = round(((worker_started_at or now) - queued_at) * 1000, 3)
                details['remaining_budget_ms'] = round(max(0, budget.deadline - now) * 1000, 3)
                details['cancellation_requested'] = budget.cancelled.is_set()

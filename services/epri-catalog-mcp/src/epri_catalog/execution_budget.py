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

from .errors import SourceError

_current = ContextVar('independent_mcp_execution_budget', default=None)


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

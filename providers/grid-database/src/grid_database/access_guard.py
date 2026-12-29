"""Single gateway process admission guard for Dameng reads (matches Admission.lean)."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
from typing import Any

from data_gateway.source_errors import SourceError

LOG = logging.getLogger(__name__)

MAX_PENDING = 2  # Excludes one active call.
FAILURES_TO_OPEN = 3
COOLDOWN_SECONDS = 300
QUEUE_SECONDS = 2
SCHEMA = 'gateway-source-access/1'

_CATALOG_MARKERS = (
    'ALL_TABLES',
    'ALL_VIEWS',
    'ALL_TAB_COLUMNS',
    'ALL_CONSTRAINTS',
    'ALL_IND_COLUMNS',
    'SG_META_',
    'SG_DIC_',
    'SG_SYS_MEAS_B',
)
_FAILURE_REASONS = frozenset({'query_timeout', 'source_timeout', 'source_busy', 'source_not_connected'})


def queue_step(duplicate: bool, full: bool) -> str:
    return 'duplicate' if duplicate else 'queue_full' if full else 'enqueue'


def dispatch_step(cooling: bool, expired: bool, waiting: bool) -> str:
    if cooling:
        return 'circuit_open'
    if expired:
        return 'deadline'
    return 'wait' if waiting else 'send'


def next_failures(failures: int, ok: bool) -> int:
    return 0 if ok else min(failures + 1, FAILURES_TO_OPEN)


def lane(sql: str) -> str:
    upper = (sql or '').upper()
    if any(marker in upper for marker in _CATALOG_MARKERS):
        return 'catalog'
    return 'series'


class DamengGate:
    """Bounded per-lane concurrency gate with cooldown circuit breaker and no auto-retry."""

    def __init__(self, name: str, interval: float, clock=time.monotonic, sleep=time.sleep):
        self.name = name
        self.interval = interval
        self.clock = clock
        self.sleep = sleep
        self.lock = threading.Lock()
        self.state = threading.Lock()
        self.pending: set[bytes] = set()
        self.next_start = 0.0
        self.closed_until = 0.0
        self.failures = 0

    def reject(self, reason: str) -> None:
        LOG.warning('dameng_guard lane=%s blocked=%s', self.name, reason)
        raise SourceError('source_busy', f'Dameng {self.name} lane rejected request: {reason}')

    def _request_key(self, sql: str, parameters: Any, max_rows: int) -> bytes:
        payload = json.dumps(
            {'sql': sql, 'params': list(parameters or ()), 'max_rows': max_rows},
            sort_keys=True,
            default=str,
            separators=(',', ':'),
        ).encode('utf-8')
        return hashlib.sha256(payload).digest()

    def run(self, send, sql: str, parameters: Any, max_rows: int, timeout: float):
        start = self.clock()
        if not math.isfinite(timeout) or timeout <= 0.1:
            self.reject('deadline')
        deadline = start + timeout
        key = self._request_key(sql, parameters, max_rows)
        with self.state:
            step = queue_step(key in self.pending, len(self.pending) >= 1 + MAX_PENDING)
            if step != 'enqueue':
                self.reject(step)
            self.pending.add(key)
        try:
            wait_budget = max(0.0, min(QUEUE_SECONDS, deadline - self.clock() - 0.1))
            if not self.lock.acquire(timeout=wait_budget):
                self.reject('queue_timeout')
            try:
                now = self.clock()
                wait = max(0.0, self.next_start - now)
                step = dispatch_step(now < self.closed_until, now + wait + 0.1 >= deadline, wait > 0)
                if step == 'wait':
                    self.sleep(wait)
                    now = self.clock()
                    step = dispatch_step(now < self.closed_until, deadline - now <= 0.1, now < self.next_start)
                if step != 'send':
                    self.reject('deadline' if step == 'wait' else step)
                self.next_start = now + self.interval
                try:
                    response = send()
                except Exception as exc:
                    is_transport_failure = (
                        (isinstance(exc, SourceError) and exc.reason in _FAILURE_REASONS)
                        or isinstance(exc, (TimeoutError, ConnectionError))
                    )
                    if is_transport_failure:
                        self.failures = next_failures(self.failures, False)
                        self.next_start = max(self.next_start, self.clock() + self.interval)
                        if self.failures == FAILURES_TO_OPEN:
                            self.closed_until = self.clock() + COOLDOWN_SECONDS
                            LOG.warning('dameng_guard lane=%s open_seconds=%d', self.name, COOLDOWN_SECONDS)
                    raise
                self.failures = next_failures(self.failures, True)
                return response
            finally:
                self.lock.release()
        finally:
            with self.state:
                self.pending.discard(key)


GATES = {
    'catalog': DamengGate('catalog', 0.1),
    'series': DamengGate('series', 0.5),
}


class GuardedSession:
    """Wrap a Dameng session so each read() passes through its per-lane DamengGate."""

    def __init__(self, session: Any, timeout: float = 20.0):
        self._session = session
        self._timeout = timeout

    def read(self, sql: str, parameters=(), max_rows: int = 1000):
        from data_gateway.execution_budget import remaining_timeout

        timeout = remaining_timeout(self._timeout)
        gate = GATES[lane(sql)]
        return gate.run(lambda: self._session.read(sql, parameters, max_rows), sql, parameters, max_rows, timeout)

    def __getattr__(self, name: str):
        return getattr(self._session, name)


PROTECTED = frozenset(
    """
query_source_records query_object_series query_database_series
discover_metric_sources get_metric_availability get_metric_coverage_report
align_object_metrics execute_data_query execute_readonly_sql
profile_data_table check_data_relation find_business_objects
get_business_object find_related_objects list_object_metrics
search_data_catalog describe_data_table describe_source_table
query_grid_weather summarize_grid_weather_days align_grid_weather_with_metric
find_weather_stations query_distribution_events summarize_distribution_outages
query_transfer_plans find_transfer_routes get_section_definition
get_transfer_route_paths list_power_resources get_power_resource
summarize_region_resources list_region_objects get_region_members
get_network_connectivity
""".split()
)


def policy(names) -> dict[str, Any]:
    return {
        'schema': SCHEMA,
        'scope': 'gateway_process',
        'auto_retry': False,
        'protected_tools': sorted(PROTECTED.intersection(names)),
        'client_max_inflight': 1,
        'max_pending': MAX_PENDING,
        'queue_seconds': QUEUE_SECONDS,
        'failures_to_open': FAILURES_TO_OPEN,
        'cooldown_seconds': COOLDOWN_SECONDS,
        'lanes': {
            name: {'interval_ms': int(g.interval * 1000), 'max_inflight': 1}
            for name, g in GATES.items()
        },
    }

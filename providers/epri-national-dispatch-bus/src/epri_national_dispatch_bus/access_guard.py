"""Single gateway process admission, shared by all national clients and jobs."""

import hashlib
import json
import logging
import math
import threading
import time
from .source import BridgeError

LOG = logging.getLogger(__name__)


def lane(request):
    table = str((request.get("params") or {}).get("tablenameeng", "")).upper()
    if (
        request.get("service", "").startswith("dcloud.bigdata.measure.")
        or request.get("query_class")
        in {"history_detail", "historical_aggregate", "raw_measurement"}
        or "_MEA_" in table
        or "_H_STA_" in table
    ):
        return "measurement"
    return "model"


MAX_PENDING = 2  # Excludes one active call.
FAILURES_TO_OPEN = 3
COOLDOWN_SECONDS = 300
QUEUE_SECONDS = 2


def queue_step(duplicate, full):
    return "duplicate" if duplicate else "queue_full" if full else "enqueue"


def dispatch_step(cooling, expired, waiting):
    if cooling:
        return "circuit_open"
    if expired:
        return "deadline"
    return "wait" if waiting else "send"


def next_failures(failures, ok):
    return 0 if ok else min(failures + 1, FAILURES_TO_OPEN)


class Gate:
    def __init__(self, name, interval, clock=time.monotonic, sleep=time.sleep):
        self.name, self.interval, self.clock, self.sleep = name, interval, clock, sleep
        self.lock = threading.Lock()
        self.state = threading.Lock()
        self.pending = set()
        self.next_start = self.closed_until = 0
        self.failures = 0

    def reject(self, reason):
        LOG.warning("national_guard lane=%s blocked=%s", self.name, reason)
        notice(self, "source_" + reason, False)
        raise BridgeError("source_busy")

    def run(self, send, request, timeout):
        start = self.clock()
        if not math.isfinite(timeout) or timeout <= 0.1:
            self.reject("deadline")
        deadline = start + timeout
        key = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).digest()
        with self.state:
            step = queue_step(key in self.pending, len(self.pending) >= 1 + MAX_PENDING)
            if step != "enqueue":
                self.reject(step)
            self.pending.add(key)
        try:
            if not self.lock.acquire(timeout=max(0, min(QUEUE_SECONDS, deadline - self.clock() - 0.1))):
                self.reject("queue_timeout")
            try:
                now = self.clock()
                wait = max(0, self.next_start - now)
                step = dispatch_step(now < self.closed_until, now + wait + 0.1 >= deadline, wait > 0)
                if step == "wait":
                    self.sleep(wait)
                    now = self.clock()
                    step = dispatch_step(now < self.closed_until, deadline - now <= 0.1, now < self.next_start)
                if step != "send":
                    self.reject("deadline" if step == "wait" else step)
                self.next_start = now + self.interval
                try:
                    response = send(request, deadline - now)
                except BridgeError as exc:
                    if exc.reason in {
                        "source_timeout",
                        "source_busy",
                        "bridge_unavailable",
                        "bridge_transport_error",
                        "bridge_exited",
                        "bridge_closed_before_response",
                    }:
                        self.failures = next_failures(self.failures, False)
                        self.next_start = max(
                            self.next_start, self.clock() + self.interval
                        )
                        if self.failures == FAILURES_TO_OPEN:
                            self.closed_until = self.clock() + COOLDOWN_SECONDS
                            LOG.warning(
                                "national_guard lane=%s open_seconds=300", self.name
                            )
                        notice(self, exc.reason, True)
                    raise
                self.failures = next_failures(self.failures, True)
                return response
            finally:
                self.lock.release()
        finally:
            with self.state:
                self.pending.remove(key)


GATES = {"measurement": Gate("measurement", 1.0), "model": Gate("model", 0.5)}


def protect(send):
    def guarded(request, timeout):
        from data_gateway.execution_budget import remaining_timeout

        return GATES[lane(request)].run(send, request, remaining_timeout(timeout))

    return guarded


# Only operations that may initiate upstream reads. Status, cancellation and
# retrieval of materialized data deliberately remain available during cooldown.
PROTECTED = frozenset(
    """
discover_national_bus search_national_directory lookup_national_dictionary
query_national_model_records get_national_grid_model get_national_grid_case
prepare_national_query advance_national_query discover_national_measurements
query_national_month_features sample_national_measurement_windows prepare_national_measurement_query
fetch_national_measurements advance_national_delivery
""".split()
)
SCHEMA = "gateway-source-access/1"


def policy(names):
    return dict(
        schema=SCHEMA,
        scope="gateway_process",
        auto_retry=False,
        protected_tools=sorted(PROTECTED.intersection(names)),
        client_max_inflight=1,
        max_pending=MAX_PENDING,
        queue_seconds=QUEUE_SECONDS,
        failures_to_open=FAILURES_TO_OPEN,
        cooldown_seconds=COOLDOWN_SECONDS,
        lanes={
            name: dict(interval_ms=int(g.interval * 1000), max_inflight=1)
            for name, g in GATES.items()
        },
    )


def notice(gate, reason, sent):
    from .operations import SOURCE_CALLS

    counter = SOURCE_CALLS.get()
    if counter is None or len(counter) < 3:
        return
    remaining = max(0, math.ceil(gate.closed_until - gate.clock()))
    counter[2].update(
        schema=SCHEMA,
        lane=gate.name,
        reason="source_circuit_open" if remaining else reason,
        trigger=reason,
        source_access_attempted=sent,
        retryable=False,
        retry_after_seconds=remaining or (30 if sent else 2),
    )


def projection(counter):
    return (
        {"source_access_policy": dict(counter[2])}
        if len(counter) > 2 and counter[2]
        else {}
    )

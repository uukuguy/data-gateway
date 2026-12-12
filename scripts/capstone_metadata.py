"""Shared client policy, time bounds and source revision checks. No database access."""

from datetime import datetime
import re

POLICY = {
    "schema": "capstone-data-gateway/2",
    "resource_id": "data-gateway",
    "namespace": "data_gateway_",
    "admission": "trusted-service-safe-effects",
}


_LOCAL_TIME = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)"
    r"(?:\.([0-9]{1,9}))?"
)


def local_time_key(value):
    """Compare ISO source-local bounds without rounding away fractional seconds."""
    match = _LOCAL_TIME.fullmatch(value) if isinstance(value, str) else None
    if not match or (match[2] and len(match[1]) != 19):
        raise ValueError("Expected a local ISO date or timestamp without an offset")
    return datetime.fromisoformat(match[1]), int((match[2] or "").ljust(9, "0"))


class EvidenceRevision:
    """Pin one local SQLite evidence set. A failed comparison invalidates the set."""

    def __init__(self):
        self._revision = None
        self._invalid = False

    def guard(self):
        if self._invalid:
            raise ValueError("restart the evidence set")
        return (
            {}
            if self._revision is None
            else {"expected_source_revision": self._revision}
        )

    def reject_changed_source(self):
        self._invalid = True
        raise ValueError("SQLite source revision changed")

    def observe(self, data):
        revision = data.get("source_revision")
        if self._invalid:
            raise ValueError("restart the evidence set")
        if not isinstance(revision, str) or not re.fullmatch(
            r"sqlite-v1:[0-9a-f]{64}", revision
        ):
            self._invalid = True
            raise ValueError("missing or unsupported SQLite source revision")
        if self._revision is not None and self._revision != revision:
            self.reject_changed_source()
        self._revision = revision

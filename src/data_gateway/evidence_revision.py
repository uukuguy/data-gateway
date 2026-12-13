"""Task-scoped version binding for reads from the same SQLite source."""

import re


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

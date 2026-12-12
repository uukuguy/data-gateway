"""Bind independent local SQLite checks to the native MCP evidence revision."""

from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3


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


def _revision(source, paths):
    # Reproduce the public sqlite-v1 comparison independently of either service.
    files = {}
    for path in paths:
        for candidate in (path, Path(str(path) + "-wal")):
            try:
                info = candidate.stat()
            except FileNotFoundError:
                if candidate == path:
                    raise ValueError("SQLite evidence file missing") from None
                continue
            if info.st_size or candidate == path:
                files[str(candidate)] = [info.st_ino, info.st_size, info.st_mtime_ns]
    encoded = json.dumps({"source": source, "revision": files}, sort_keys=True).encode()
    return "sqlite-v1:" + hashlib.sha256(encoded).hexdigest()


class LocalEvidence(EvidenceRevision):
    def __init__(self, source, readers):
        super().__init__()
        self._source = source
        self._readers = readers
        self._versions = self._data_versions()
        self.check()

    def _data_versions(self):
        # Values are comparable only on the same open connection. Do not hold
        # a read transaction across calls: doing so would hide later commits.
        return tuple(
            db.execute("PRAGMA data_version").fetchone()[0]
            for db in self._readers.values()
        )

    def check(self):
        try:
            self.observe({"source_revision": _revision(self._source, self._readers)})
            if self._data_versions() != self._versions:
                raise ValueError("SQLite commit during evidence collection")
        except (OSError, sqlite3.Error, ValueError):
            self._invalid = True
            raise


@contextmanager
def watch_sqlite(source, *paths):
    if not paths:
        raise ValueError("SQLite evidence files required")
    with ExitStack() as stack:
        readers = {}
        for path in dict.fromkeys(Path(p).resolve() for p in paths):
            db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            readers[path] = stack.enter_context(closing(db))
        evidence = LocalEvidence(source, readers)
        yield evidence
        # Validate again after the last local read and before returning a report.
        evidence.check()


def watch_copy(source, directory):
    return watch_sqlite(
        source, directory / "metadata.sqlite", directory / "data.sqlite"
    )

"""Persistent, capacity-bounded LRU cache with optional expiry and bounded operation locks."""
from collections import OrderedDict
from contextlib import closing, contextmanager
import copy
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
import weakref
from .diagnostics import span


LOG = logging.getLogger('data_gateway')


class ResultCache:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        # Companion stores keep their configured location after a memory fallback.
        self.configured_path = self.path
        self.entries = OrderedDict()
        self.operation_locks = weakref.WeakValueDictionary()
        self.bytes = 0
        self.lock = threading.Lock()
        self._clock_mark = None
        self._clock_lock = threading.Lock()
        self._initialized_paths = set()

    def effective_now(self):
        """Monotonic high-water mark. A backward civil clock does not shrink cache age."""
        with self._clock_lock:
            wall, mono = time.time(), time.monotonic()
            if self._clock_mark is not None:
                previous, tick = self._clock_mark
                wall = max(wall, previous + (mono - tick))
            self._clock_mark = (wall, mono)
            return wall

    def operation_lock(self, identity):
        # Callers retain a strong reference while waiting or using the lock.
        with self.lock:
            lock = self.operation_locks.get(identity)
            if lock is None:
                lock = threading.Lock()
                self.operation_locks[identity] = lock
            return lock

    @contextmanager
    def guard(self):
        with span('cache.lock.wait'):
            self.lock.acquire()
        try:
            yield
        finally:
            self.lock.release()

    @property
    def storage(self):
        return 'sqlite' if self.path is not None else 'memory'

    @contextmanager
    def _database(self, *, write=True):
        key = str(self.path)
        needs_init = key not in self._initialized_paths or not self.path.is_file()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=5)) as connection:
            if needs_init:
                connection.execute('PRAGMA auto_vacuum=FULL')
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute('''CREATE TABLE IF NOT EXISTS results (
                    key TEXT PRIMARY KEY, created REAL NOT NULL, ttl REAL,
                    accessed INTEGER NOT NULL, size INTEGER NOT NULL, payload TEXT NOT NULL)''')
                self._initialized_paths.add(key)
            if write:
                with connection:
                    connection.execute('BEGIN IMMEDIATE')
                    yield connection
            else:
                yield connection

    def _fallback(self, error):
        LOG.warning('Persistent statistics cache unavailable (%s); using bounded memory cache', type(error).__name__)
        if self.path is not None:
            self._initialized_paths.discard(str(self.path))
        self.path = None

    @staticmethod
    def _trim_database(db, now, entries, max_bytes):
        entries = max(0, entries)
        max_bytes = max(0, max_bytes)
        db.execute('DELETE FROM results WHERE ttl IS NOT NULL AND created + ttl <= ?', (now,))
        while True:
            count, size = db.execute('SELECT COUNT(*), COALESCE(SUM(size),0) FROM results').fetchone()
            if count <= entries and size <= max_bytes:
                break
            with span('cache.evict') as details:
                details['reason'] = 'capacity'
                db.execute('DELETE FROM results WHERE key=(SELECT key FROM results ORDER BY accessed, key LIMIT 1)')

    def _remove(self, key):
        if self.path is not None:
            try:
                with self._database() as db:
                    db.execute('DELETE FROM results WHERE key=?', (key,))
                return
            except (OSError, sqlite3.Error) as error:
                self._fallback(error)
        entry = self.entries.pop(key, None)
        if entry:
            self.bytes -= entry[3]

    def _read(self, key, entries, max_bytes):
        now = self.effective_now()
        if self.path is not None:
            try:
                with self._database() as db:
                    self._trim_database(db, now, entries, max_bytes)
                    if entries <= 0:
                        return None
                    row = db.execute('SELECT created, ttl, payload FROM results WHERE key=?', (key,)).fetchone()
                    if row:
                        with span('cache.decode'):
                            value = json.loads(row[2])
                        db.execute('UPDATE results SET accessed=(SELECT COALESCE(MAX(accessed),0)+1 FROM results) WHERE key=?', (key,))
                        return value, max(0.0, now - row[0]), row[1]
                return None
            except (OSError, sqlite3.Error, ValueError) as error:
                LOG.warning('Persistent statistics cache read failed (%s); this lookup is a miss', type(error).__name__)
        for candidate, entry in list(self.entries.items()):
            if entry[1] is not None and now - entry[0] >= entry[1]:
                self._remove(candidate)
        while len(self.entries) > max(0, entries) or self.bytes > max(0, max_bytes):
            self._remove(next(iter(self.entries)))
        if entries <= 0:
            return None
        cached = self.entries.get(key)
        if cached:
            self.entries.move_to_end(key)
            return copy.deepcopy(cached[2]), max(0.0, now - cached[0]), cached[1]
        return None

    def _set_ttl(self, key, ttl):
        if self.path is not None:
            try:
                with self._database() as db:
                    db.execute('UPDATE results SET ttl=? WHERE key=?', (ttl, key))
                return
            except (OSError, sqlite3.Error) as error:
                self._fallback(error)
        cached = self.entries.get(key)
        if cached:
            self.entries[key] = (cached[0], ttl, cached[2], cached[3])

    def _store(self, key, value, ttl, entries, max_bytes, *, observed_at=None):
        """A deferred observation ages from acquisition and cannot replace newer evidence."""
        with span('cache.encode'):
            payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
        size = len(payload.encode('utf-8'))
        if entries <= 0 or (ttl is not None and ttl <= 0) or size > max_bytes:
            return False
        now = self.effective_now()
        created = now if observed_at is None else observed_at
        if observed_at is not None and ttl is not None and created + ttl <= now:
            return False
        if self.path is not None:
            try:
                with self._database() as db:
                    if observed_at is not None:
                        # _database holds BEGIN IMMEDIATE across comparison and replacement.
                        row = db.execute('SELECT created FROM results WHERE key=?', (key,)).fetchone()
                        if row and row[0] > created:
                            return False
                    db.execute('DELETE FROM results WHERE key=?', (key,))
                    self._trim_database(db, now, entries - 1, max_bytes - size)
                    sequence = db.execute('SELECT COALESCE(MAX(accessed),0)+1 FROM results').fetchone()[0]
                    db.execute('INSERT INTO results VALUES(?,?,?,?,?,?)', (key, created, ttl, sequence, size, payload))
                return True
            except (OSError, sqlite3.Error) as error:
                self._fallback(error)
        if observed_at is not None and key in self.entries and self.entries[key][0] > created:
            return False
        self._remove(key)
        self.entries[key] = (created, ttl, copy.deepcopy(value), size)
        self.bytes += size
        while len(self.entries) > entries or self.bytes > max_bytes:
            self._remove(next(iter(self.entries)))
        return True

    def info(self):
        with self.lock:
            if self.path is not None:
                try:
                    with self._database(write=False) as db:
                        count, size = db.execute('SELECT COUNT(*), COALESCE(SUM(size),0) FROM results').fetchone()
                    return {'storage': 'sqlite', 'entries': count, 'bytes': size}
                except (OSError, sqlite3.Error) as error:
                    self._fallback(error)
            return {'storage': 'memory', 'entries': len(self.entries), 'bytes': self.bytes}


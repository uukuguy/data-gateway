"""Bounded per-instance shard journal. SQL transactions never span source I/O."""

from contextlib import contextmanager, closing
import fcntl
import json
import os
import sqlite3
import time
from uuid import uuid4

from .progressive_discovery import canonical, fingerprint


class SeriesStore:
    def __init__(
        self, root, *, ttl=86400, max_bytes=128 << 20, max_jobs=1024, clock=time.time
    ):
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root, self.clock, self.ttl = root, clock, ttl
        self.max_bytes, self.max_jobs = max_bytes, max_jobs
        self.path = root / "series.sqlite"
        with self.tx() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs(
                    ref TEXT PRIMARY KEY, owner TEXT, plan BLOB, digest TEXT,
                    state TEXT, expires REAL, updated REAL, reason TEXT);
                CREATE TABLE IF NOT EXISTS shards(
                    ref TEXT REFERENCES jobs(ref) ON DELETE CASCADE,
                    seq INTEGER, digest TEXT, payload BLOB, cache_key TEXT,
                    cache_until REAL, PRIMARY KEY(ref,seq));
                CREATE TABLE IF NOT EXISTS shard_progress(
                    ref TEXT PRIMARY KEY REFERENCES jobs(ref) ON DELETE CASCADE,
                    completed INTEGER NOT NULL);
                CREATE TRIGGER IF NOT EXISTS track_shard_progress AFTER INSERT ON shards
                BEGIN
                    INSERT INTO shard_progress VALUES(NEW.ref, NEW.seq + 1)
                    ON CONFLICT(ref) DO UPDATE SET completed=max(completed,excluded.completed);
                END;
                INSERT OR IGNORE INTO shard_progress
                    SELECT ref,max(seq)+1 FROM shards GROUP BY ref;
                CREATE TABLE IF NOT EXISTS cache_writers(
                    ref TEXT PRIMARY KEY REFERENCES jobs(ref) ON DELETE CASCADE,
                    cache_key TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS writer_index ON cache_writers(cache_key);
                CREATE INDEX IF NOT EXISTS cache_index ON shards(cache_key,cache_until DESC);
                CREATE INDEX IF NOT EXISTS expiry_index ON jobs(expires);
            """)
        os.chmod(self.path, 0o600)

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @contextmanager
    def lease(self, ref):
        # Shared compatibility lock excludes legacy workers using the old
        # exclusive stripe, without serializing unrelated plans on new workers.
        stripe = self.root / f"lock-{int(fingerprint(ref)[:2], 16)}"
        with stripe.open("a") as legacy:
            try:
                fcntl.flock(legacy, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            # Serialize lock-file creation with expiry. Never hold SQL across I/O.
            with self.tx() as db:
                if not db.execute(
                    "SELECT 1 FROM jobs WHERE ref=? AND expires>?", (ref, self.clock())
                ).fetchone():
                    raise ValueError("analysis_reference_unavailable")
                lock = self._lock_path(ref).open("a")
            with lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    yield False
                else:
                    yield True

    def _lock_path(self, ref):
        return self.root / ("plan-lock-" + fingerprint(ref))

    @contextmanager
    def _allocate(self, incoming, ref=None):
        # Only expiry cleanup has run when admission fails. Commit it before
        # reporting rejection, keeping successful checks and writes atomic.
        with self.tx() as db:
            reason = self._quota(db, incoming, ref)
            if reason is None:
                yield db
                return
        raise ValueError(reason)

    def _quota(self, db, incoming, ref):
        now = self.clock()
        for (ref,) in db.execute("SELECT ref FROM jobs WHERE expires<=?", (now,)):
            self._lock_path(ref).unlink(missing_ok=True)
        db.execute("DELETE FROM jobs WHERE expires<=?", (now,))
        size = db.execute(
            """SELECT coalesce(sum(length(plan)),0) +
                (SELECT coalesce(sum(length(payload)),0) FROM shards) FROM jobs"""
        ).fetchone()[0]
        if size + incoming > self.max_bytes:
            return "analysis_storage_exhausted"
        if ref is None:
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0] >= self.max_jobs:
                return "analysis_storage_exhausted"
        else:
            used = db.execute(
                "SELECT coalesce(sum(length(payload)),0) FROM shards WHERE ref=?",
                (ref,),
            ).fetchone()[0]
            if used + incoming > 16 << 20:
                return "analysis_byte_budget"
        return None

    def monitor_state(self):
        with closing(
            sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1
            )
        ) as db:
            return [
                dict(
                    job_id=ref,
                    state=state,
                    type="measurement_query",
                    completed_shards=count,
                    total_shards=total,
                )
                for ref, state, count, total in db.execute(
                    """
                SELECT ref,state,(SELECT count(*) FROM shards s WHERE s.ref=jobs.ref),
                       json_array_length(CAST(plan AS TEXT),'$.shards')
                FROM jobs WHERE expires>? ORDER BY state='running' DESC,updated DESC LIMIT 51""",
                    (self.clock(),),
                )
            ]

    def create(self, owner, plan):
        ref = uuid4().hex
        expires = self.clock() + self.ttl
        payload = canonical(plan)
        with self._allocate(len(payload)) as db:
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,NULL)",
                (
                    ref,
                    owner,
                    payload,
                    fingerprint(plan),
                    "queued",
                    expires,
                    self.clock(),
                ),
            )
        return ref

    def load(self, ref, owner):
        with self.tx() as db:
            record = db.execute(
                """SELECT jobs.*, coalesce((SELECT completed FROM shard_progress
                            WHERE ref=jobs.ref),0) AS completed
                        FROM jobs WHERE ref=? AND owner=? AND expires>?""",
                (ref, owner, self.clock()),
            ).fetchone()
            if not record:
                raise ValueError("analysis_reference_unavailable")
            job = dict(record)
            # A missing middle or trailing shard must not rewind a resumed source read.
            indices = db.execute(
                "SELECT count(*),min(seq),max(seq) FROM shards WHERE ref=?", (ref,)
            ).fetchone()
            n = job["completed"]
            if indices[0] != n or (n and (indices[1] != 0 or indices[2] != n - 1)):
                raise ValueError("analysis_checksum_failed")
            job["plan"] = json.loads(job["plan"])
            if "shards" in job["plan"]:
                total = len(job["plan"]["shards"])
                if n > total or (job["state"] == "succeeded" and n != total):
                    raise ValueError("analysis_checksum_failed")
            if fingerprint(job["plan"]) != job["digest"]:
                raise ValueError("analysis_checksum_failed")
            return job

    def mark(self, ref, state, reason=None):
        with self.tx() as db:
            return db.execute(
                """UPDATE jobs SET state=?,reason=?,updated=? WHERE ref=?
                             AND state NOT IN ('cancelled','succeeded') AND expires>?""",
                (state, reason, self.clock(), ref, self.clock()),
            ).rowcount

    def append(self, ref, seq, page, key, ttl, final):
        payload = canonical(page)
        with self._allocate(len(payload), ref) as db:
            changed = db.execute(
                """UPDATE jobs SET state=?,updated=? WHERE ref=?
                                   AND state='running' AND expires>?""",
                ("succeeded" if final else "paused", self.clock(), ref, self.clock()),
            ).rowcount
            if not changed:
                return False
            writer = db.execute(
                "SELECT cache_key FROM cache_writers WHERE ref=?", (ref,)
            ).fetchone()
            db.execute("DELETE FROM cache_writers WHERE ref=?", (ref,))
            # A refresh can revoke publication while the source request is in flight.
            # Always retain the result for the original plan's replay.
            if not writer or writer[0] != key:
                key = None
            if key:
                db.execute("UPDATE shards SET cache_key=NULL WHERE cache_key=?", (key,))
            db.execute(
                "INSERT INTO shards VALUES(?,?,?,?,?,?)",
                (ref, seq, fingerprint(page), payload, key, self.clock() + ttl),
            )
            return True

    @staticmethod
    def decode(row):
        page = json.loads(row["payload"])
        if fingerprint(page) != row["digest"]:
            raise ValueError("analysis_checksum_failed")
        return page

    def cached(self, owner, key, *, writer=None, refresh=False):
        """Atomically look up a shard and reserve publication on a miss."""
        with self.tx() as db:
            now = self.clock()
            if (
                writer is not None
                and not db.execute(
                    """SELECT 1 FROM jobs WHERE ref=? AND owner=?
                   AND state='running' AND expires>?""",
                    (writer, owner, now),
                ).fetchone()
            ):
                raise ValueError("analysis_reference_unavailable")
            if refresh:
                db.execute("UPDATE shards SET cache_key=NULL WHERE cache_key=?", (key,))
                db.execute("DELETE FROM cache_writers WHERE cache_key=?", (key,))
            else:
                row = db.execute(
                    """SELECT s.payload,s.digest FROM shards s JOIN jobs j USING(ref)
                        WHERE s.cache_key=? AND s.cache_until>? AND j.owner=? AND j.expires>?
                        AND j.state='succeeded' LIMIT 1""",
                    (key, now, owner, now),
                ).fetchone()
                if row:
                    return self.decode(row)
            if writer:
                db.execute(
                    "INSERT OR REPLACE INTO cache_writers VALUES(?,?)", (writer, key)
                )
            return None

    def page(self, ref, owner, seq):
        with self.tx() as db:
            row = db.execute(
                """SELECT s.payload,s.digest FROM shards s JOIN jobs j USING(ref)
                            WHERE j.ref=? AND j.owner=? AND j.expires>? AND s.seq=?""",
                (ref, owner, self.clock(), seq),
            ).fetchone()
            if row is None:
                raise ValueError("analysis_shard_unavailable")
            return self.decode(row)

    def pages(self, ref, owner):
        with self.tx() as db:
            return [
                self.decode(row)
                for row in db.execute(
                    """SELECT s.payload,s.digest
                       FROM shards s JOIN jobs j USING(ref) WHERE j.ref=? AND j.owner=?
                       AND j.expires>? ORDER BY s.seq""",
                    (ref, owner, self.clock()),
                )
            ]

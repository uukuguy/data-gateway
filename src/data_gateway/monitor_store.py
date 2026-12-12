"""Bounded local projection of diagnostic spans. No packets or raw lines in SQLite."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
import sqlite3
from .diagnostics import identifier

CST = timezone(timedelta(hours=8))
WIDTH = {"1s": 1, "5s": 5, "1m": 60, "1h": 3600, "1d": 86400, "1mo": None}
FILTERS = {"provider", "task_id", "run_id", "request_id", "tool", "status", "job_id"}
METRICS = (
    "tools",
    "sources",
    "responses",
    "request_errors",
    "source_errors",
    "unknown",
)
DAY = 86400


def bucket(t, grain):
    w = WIDTH[grain]
    if w:
        return ((int(t) + 28800) // w) * w - 28800
    return int(
        datetime.fromtimestamp(t, CST)
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )


def next_bucket(t, grain):
    return t + WIDTH[grain] if WIDTH[grain] else bucket(t + 32 * DAY, grain)


def number(value):
    return value if type(value) in (int, float) and 0 <= value < 1e16 else None


def _counts(row):
    source = row["kind"] == "source"
    failed = row["status"] in ("failed", "cancelled", "error", "unavailable")
    return (
        int(not source),
        int(source),
        int(source and row["received"] == 1),
        int(not source and failed),
        int(
            source
            and (
                failed or row["business"] in ("declared_error", "proxy_reported_error")
            )
        ),
        int(source and not failed and row["business"] in (None, "unknown")),
    )


def _group():
    return dict.fromkeys(METRICS, 0) | dict(
        samples=0,
        observed=0,
        cpu_sum=0,
        cpu_n=0,
        rss_sum=0,
        rss_n=0,
        cpu_peak=None,
        rss_peak=None,
        active=None,
        jobs=None,
        tool_ms=[],
        source_ms=[],
    )


def _merge(dst, src):
    for k in (*METRICS, "samples", "observed", "cpu_sum", "cpu_n", "rss_sum", "rss_n"):
        dst[k] += src[k]
    for k in ("cpu_peak", "rss_peak", "active", "jobs"):
        if src[k] is not None:
            dst[k] = max(dst[k] or 0, src[k])


def _point(t, g):
    p = {
        "at": t,
        **{
            k: g[k]
            for k in (
                *METRICS,
                "samples",
                "observed",
                "active",
                "jobs",
                "cpu_peak",
                "rss_peak",
            )
        },
    }
    for k in ("cpu", "rss"):
        p[k] = g[k + "_sum"] / g[k + "_n"] if g[k + "_n"] else None
    for k in ("tool_ms", "source_ms"):
        values = sorted(g[k])
        p[k] = values[math.ceil(0.95 * len(values)) - 1] if values else None
    return p


class MonitorStore:
    def __init__(self, path, log):
        self.path, self.log = path, log
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.db() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS offsets(file TEXT PRIMARY KEY,pos INTEGER,sig TEXT);
            CREATE TABLE IF NOT EXISTS events(request_id TEXT,span_id TEXT,kind TEXT,at INTEGER,tool TEXT,provider TEXT,task_id TEXT,run_id TEXT,job_id TEXT,status TEXT,received INTEGER,business TEXT,elapsed_ms REAL,error_code TEXT,failure_stage TEXT,cache_hit INTEGER, dedupe TEXT, PRIMARY KEY(request_id,kind,dedupe));
            CREATE INDEX IF NOT EXISTS event_time ON events(at);
            CREATE INDEX IF NOT EXISTS event_run ON events(run_id,at);
            CREATE TABLE IF NOT EXISTS samples(at INTEGER PRIMARY KEY,process TEXT,cpu_seconds REAL,cpu REAL,rss REAL,active INTEGER,jobs INTEGER,observed INTEGER);
            CREATE TABLE IF NOT EXISTS history(at INTEGER PRIMARY KEY,payload TEXT);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value INTEGER);
            """)
        path.chmod(0o600)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("PRAGMA max_page_count=131072")
            db.row_factory = sqlite3.Row
            yield db

    def _event(self, db, row, cut, now):
        if not isinstance(row, dict) or row.get("event") not in ("started", "finished"):
            return
        stage = row.get("stage")
        if stage not in (None, "source.read", "tool.execute"):
            return
        rid = identifier(row.get("request_id"))
        source = stage == "source.read"
        span = identifier(row.get("span_id"))
        if not rid or (source and span is None):
            return
        at = datetime.fromisoformat(row["at"])
        if not at.tzinfo:
            return
        t = int(at.timestamp())
        if t < cut or t > now + 60:
            return

        def get(k):
            return identifier(row.get(k))

        provider = get("provider_id") or get("provider")
        status = get("status") if row["event"] == "finished" else "running"
        failed = status in ("failed", "error", "unavailable", "cancelled")
        business = get("source_business_result")
        received = (
            1
            if row.get("source_response_received") is True
            or get("source_outcome") == "response_received"
            else None
        )
        cache = row.get("cache_hit")
        cache = int(cache) if isinstance(cache, bool) else None
        failure = (
            stage
            if failed or business in ("declared_error", "proxy_reported_error")
            else None
        )
        if stage == "tool.execute":
            db.execute(
                """UPDATE events SET provider=coalesce(provider,?),job_id=coalesce(job_id,?),cache_hit=coalesce(cache_hit,?),failure_stage=coalesce(failure_stage,?) WHERE request_id=? AND kind='tool'""",
                (provider, get("job_id"), cache, failure, rid),
            )
            return
        kind = "source" if source else "tool"
        db.execute(
            """INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(request_id,kind,dedupe) DO UPDATE SET
          status=excluded.status,provider=coalesce(excluded.provider,provider),job_id=coalesce(excluded.job_id,job_id),
          received=excluded.received,business=excluded.business,elapsed_ms=excluded.elapsed_ms,error_code=excluded.error_code,
          failure_stage=coalesce(excluded.failure_stage,failure_stage),cache_hit=coalesce(excluded.cache_hit,cache_hit)
          WHERE events.status='running'""",
            (
                rid,
                span,
                kind,
                t,
                get("tool"),
                provider,
                get("task_id"),
                get("run_id"),
                get("job_id"),
                status,
                received,
                business,
                number(row.get("elapsed_ms")),
                get("error_code"),
                failure,
                cache,
                span if source else "",
            ),
        )

    def ingest(self, now):
        now = int(now)
        info = dict(
            state="missing", lines=0, malformed=0, truncated=False, backfill=False
        )
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            cut = self._expire(db, now)
            seen = []
            if self.log:
                for n in range(5, -1, -1):
                    path = self.log.with_name(self.log.name + (f".{n}" if n else ""))
                    if not path.is_file() or path.is_symlink():
                        continue
                    if not n:
                        info["state"] = "ok"
                    with path.open("rb") as f:

                        st = os.fstat(f.fileno())
                        key = f"{st.st_dev}-{st.st_ino}"
                        seen.append(key)
                        old = db.execute(
                            "SELECT * FROM offsets WHERE file=?", (key,)
                        ).fetchone()

                        def signature(pos):
                            f.seek(max(0, pos - 128))
                            return hashlib.sha256(f.read(min(128, pos))).hexdigest()

                        pos = old["pos"] if old else 0
                        if not old:
                            info["backfill"] = True
                        if pos > st.st_size or old and signature(pos) != old["sig"]:
                            info["truncated"] = True
                            pos = 0
                        f.seek(pos)
                        while info["lines"] < 10000:
                            line = f.readline(65537)
                            if not line:
                                break
                            if len(line) > 65536:
                                while line and not line.endswith(b"\n"):
                                    line = f.readline(65537)
                                info["malformed"] += 1
                            elif not line.endswith(b"\n"):
                                break
                            else:
                                try:
                                    self._event(db, json.loads(line), cut, now)
                                except (
                                    TypeError,
                                    ValueError,
                                    KeyError,
                                    OverflowError,
                                    RecursionError,
                                    OSError,
                                ):
                                    info["malformed"] += 1
                            pos = f.tell()
                            info["lines"] += 1
                        db.execute(
                            "REPLACE INTO offsets VALUES(?,?,?)",
                            (key, pos, signature(pos)),
                        )
            for row in db.execute("SELECT file FROM offsets").fetchall():
                if row[0] not in seen:
                    db.execute("DELETE FROM offsets WHERE file=?", (row[0],))
            if info["lines"] >= 10000:
                info["state"] = "backfilling"
        return info

    def sample(self, t, snapshot, observed=True):
        data = snapshot or {}
        process = identifier(data.get("process"))
        seconds = number(data.get("cpu_seconds"))
        jobs = data.get("running_jobs")
        with self.db() as db:
            prev = db.execute("SELECT * FROM samples WHERE at=?", (t - 1,)).fetchone()
            cpu = None
            if (
                prev
                and process
                and prev["process"] == process
                and seconds is not None
                and prev["cpu_seconds"] is not None
                and seconds >= prev["cpu_seconds"]
            ):
                cpu = round((seconds - prev["cpu_seconds"]) * 100, 3)
            db.execute(
                "REPLACE INTO samples VALUES(?,?,?,?,?,?,?,?)",
                (
                    t,
                    process,
                    seconds,
                    cpu,
                    number(data.get("rss_bytes")),
                    number(data.get("active")),
                    number(jobs),
                    int(observed),
                ),
            )

    def _expire(self, db, now):
        cutoff = bucket(now - 7 * DAY, "1m")
        previous = db.execute("SELECT value FROM meta WHERE key='cut'").fetchone()
        if previous and previous[0] >= cutoff:
            return previous[0]
        if previous:
            groups = {}
            self._aggregate(db, previous[0], cutoff, "1m", {}, groups)
            for t, g in groups.items():
                # Historical minutes keep additive statistics, never approximate P95.
                g.pop("tool_ms")
                g.pop("source_ms")
                db.execute("REPLACE INTO history VALUES(?,?)", (t, json.dumps(g)))
            db.execute("DELETE FROM events WHERE at<?", (cutoff,))
            db.execute("DELETE FROM samples WHERE at<?", (cutoff,))
            db.execute("DELETE FROM history WHERE at<?", (now - 366 * DAY,))
        db.execute("REPLACE INTO meta VALUES('cut',?)", (cutoff,))
        return cutoff

    def _aggregate(self, db, start, end, grain, filters, groups):
        if not filters.keys() <= FILTERS:
            raise ValueError("invalid filter")
        where = "at>=? AND at<?" + "".join(f" AND {k}=?" for k in filters)
        args = (start, end, *filters.values())

        def group(t):
            key = bucket(t, grain)
            if key not in groups:
                groups[key] = _group()
            return groups[key]

        for row in db.execute("SELECT * FROM events WHERE " + where, args):
            g = group(row["at"])
            for key, value in zip(METRICS, _counts(row)):
                g[key] += value
            if row["elapsed_ms"] is not None:
                g[row["kind"] + "_ms"].append(row["elapsed_ms"])
        for row in db.execute(
            "SELECT * FROM samples WHERE at>=? AND at<?", (start, end)
        ):
            g = group(row["at"])
            g["samples"] += 1
            g["observed"] += row["observed"]
            for k in ("cpu", "rss"):
                if row[k] is not None:
                    g[k + "_sum"] += row[k]
                    g[k + "_n"] += 1
                    g[k + "_peak"] = max(g[k + "_peak"] or 0, row[k])
            for k in ("active", "jobs"):
                if row[k] is not None:
                    g[k] = max(g[k] or 0, row[k])
        return where, args

    def report(self, start, end, grain, filters, offset, limit):
        groups = {}
        t = bucket(start, grain)
        while t < end:
            if len(groups) >= 2048:
                raise ValueError("too many buckets")
            groups[t] = _group()
            t = next_bucket(t, grain)
        with self.db() as db:
            db.execute("BEGIN")
            where, args = self._aggregate(db, start, end, grain, filters, groups)
            if not filters and (WIDTH[grain] or 60) >= 60:
                for t, payload in db.execute(
                    "SELECT * FROM history WHERE at>=? AND at<?", (start, end)
                ):
                    _merge(groups[bucket(t, grain)], json.loads(payload))
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM events WHERE "
                    + where
                    + " ORDER BY at DESC,rowid DESC LIMIT ? OFFSET ?",
                    (*args, limit + 1, offset),
                )
            ]
            cut = db.execute("SELECT value FROM meta WHERE key='cut'").fetchone()
        for row in rows:
            row.pop("dedupe")
        return dict(
            points=[_point(t, g) for t, g in groups.items()],
            counts={k: sum(g[k] for g in groups.values()) for k in METRICS},
            rows=rows[:limit],
            more=len(rows) > limit,
            raw_since=cut[0] if cut else None,
        )

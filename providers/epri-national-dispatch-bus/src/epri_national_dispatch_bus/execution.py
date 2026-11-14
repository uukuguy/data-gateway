"""Durable source-page execution; no production protocol or quality inference."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import timezone
from decimal import Decimal, InvalidOperation, localcontext
import base64
import fcntl
import json
from pathlib import Path
import sqlite3
import time
import uuid

from .planning import QueryPlan, aware, positive


@dataclass(frozen=True)
class Point:
    series_id: str
    time: str
    value: str | int | float | None
    unit: str
    quality: str = 'unknown'
    source_metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Page:
    points: list[Point]
    next_cursor: str | None = None
    coverage_verified: bool = False
    response_bytes: int = 0


class QueryEngine:
    def __init__(self, root, *, max_page_rows=1000, max_page_bytes=2_097_152):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.max_page_rows = positive(max_page_rows, 'max_page_rows')
        self.max_page_bytes = positive(max_page_bytes, 'max_page_bytes')
        self.path = self.root / 'queries.sqlite3'
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, plan TEXT NOT NULL, state TEXT NOT NULL,
                    source_calls INTEGER NOT NULL DEFAULT 0, max_calls INTEGER NOT NULL,
                    error TEXT, failure TEXT);
                CREATE TABLE IF NOT EXISTS shards(
                    job TEXT, idx INTEGER, state TEXT NOT NULL DEFAULT 'pending',
                    cursor TEXT, coverage INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY(job,idx));
                CREATE TABLE IF NOT EXISTS cursors(
                    job TEXT, idx INTEGER, cursor TEXT, PRIMARY KEY(job,idx,cursor));
                CREATE TABLE IF NOT EXISTS points(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    job TEXT, series TEXT, time TEXT, value TEXT, unit TEXT, quality TEXT, source_metadata TEXT NOT NULL DEFAULT '{}',
                    UNIQUE(job,series,time));
                CREATE INDEX IF NOT EXISTS result_pages ON points(job,seq);
                CREATE TABLE IF NOT EXISTS aggregates(
                    job TEXT, series TEXT, unit TEXT, n INTEGER, invalid INTEGER, unknown INTEGER,
                    total TEXT, minimum TEXT, maximum TEXT, min_time TEXT, max_time TEXT, PRIMARY KEY(job,series,unit));
            ''')
            if 'source_metadata' not in {r[1] for r in db.execute('PRAGMA table_info(points)')}:
                db.execute("ALTER TABLE points ADD COLUMN source_metadata TEXT NOT NULL DEFAULT '{}' ")
        self.path.chmod(0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _job(db, job_id):
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown job')
        return row

    def create(self, plan: QueryPlan, *, max_source_calls=10000):
        positive(max_source_calls, 'max_source_calls')
        if not isinstance(plan, QueryPlan) or not plan.shards:
            raise ValueError('A nonempty query plan is required')
        job_id = uuid.uuid4().hex
        with self._db() as db:
            db.execute('INSERT INTO jobs(id,plan,state,max_calls) VALUES(?,?,?,?)',
                       (job_id, json.dumps(plan.document()), 'queued', max_source_calls))
            db.executemany('INSERT INTO shards(job,idx) VALUES(?,?)',
                           [(job_id, s.index) for s in plan.shards])
        return job_id

    @staticmethod
    def _normalize(point, shard):
        if not isinstance(point, Point):
            raise ValueError('A source page must contain Point records')
        if any(not isinstance(v, str) or not v.strip() or len(v) > 1024
               for v in (point.series_id, point.unit)):
            raise ValueError('Point identity and unit must be explicit bounded strings')
        if point.quality not in {'valid', 'invalid', 'unknown'}:
            raise ValueError('Source quality must be explicitly interpreted or unknown')
        stamp = aware(point.time).astimezone(timezone.utc)
        if not aware(shard.start) <= stamp < aware(shard.end):
            raise ValueError('Point lies outside its half-open shard')
        value = None
        if point.value is not None:
            if isinstance(point.value, bool):
                raise ValueError('Boolean is not a measurement value')
            try:
                number = Decimal(str(point.value))
            except InvalidOperation as error:
                raise ValueError('Invalid measurement number') from error
            if not number.is_finite() or len(number.as_tuple().digits) > 100 or abs(number.adjusted()) > 100:
                raise ValueError('Measurement must be finite and within supported decimal bounds')
            value = str(number)
        elif point.quality == 'valid':
            raise ValueError('A valid measurement requires a numeric value')
        if not isinstance(point.source_metadata,dict):
            raise ValueError('Source metadata must be an object')
        metadata=json.loads(json.dumps(point.source_metadata,allow_nan=False))
        return Point(point.series_id, stamp.isoformat(), value, point.unit, point.quality, metadata)

    def _page(self, page, shard):
        if not isinstance(page, Page) or not isinstance(page.points, (list, tuple)):
            raise ValueError('Source must return a bounded Page')
        if len(page.points) > self.max_page_rows:
            raise ValueError('Source page exceeds row budget')
        if page.next_cursor is not None and (not isinstance(page.next_cursor, str) or
                                             not page.next_cursor or len(page.next_cursor) > 4096):
            raise ValueError('Invalid continuation cursor')
        if type(page.coverage_verified) is not bool or type(page.response_bytes) is not int or page.response_bytes < 0:
            raise ValueError('Invalid source-page evidence')
        points = [self._normalize(p, shard) for p in page.points]
        normalized_bytes = len(json.dumps([asdict(p) for p in points]).encode())
        if max(page.response_bytes, normalized_bytes) > self.max_page_bytes:
            raise ValueError('Source page exceeds response byte budget')
        return points

    @staticmethod
    def _insert(db, job_id, point):
        key = (job_id, point.series_id, point.time)
        metadata=json.dumps(point.source_metadata,sort_keys=True,allow_nan=False)
        existing = db.execute('SELECT value,unit,quality,source_metadata FROM points WHERE job=? AND series=? AND time=?', key).fetchone()
        if existing is not None:
            if tuple(existing) != (point.value, point.unit, point.quality, metadata):
                raise ValueError('Conflicting duplicate point or changed unit/quality')
            return
        db.execute('INSERT INTO points(job,series,time,value,unit,quality,source_metadata) VALUES(?,?,?,?,?,?,?)',
                   (*key, point.value, point.unit, point.quality, metadata))
        group = (job_id, point.series_id, point.unit)
        old = db.execute('SELECT * FROM aggregates WHERE job=? AND series=? AND unit=?', group).fetchone()
        n, invalid, unknown = (old['n'], old['invalid'], old['unknown']) if old else (0, 0, 0)
        total = Decimal(old['total']) if old else Decimal(0)
        minimum = Decimal(old['minimum']) if old and old['minimum'] is not None else None
        maximum = Decimal(old['maximum']) if old and old['maximum'] is not None else None
        min_time = old['min_time'] if old else None
        max_time = old['max_time'] if old else None
        if point.quality == 'valid':
            value = Decimal(point.value)
            # 100 decimal digits plus bounded exponent and practical count headroom.
            with localcontext() as ctx:
                ctx.prec = 512
                total += value
            n += 1
            if minimum is None or value < minimum or (value == minimum and point.time < min_time):
                minimum, min_time = value, point.time
            if maximum is None or value > maximum or (value == maximum and point.time < max_time):
                maximum, max_time = value, point.time
        elif point.quality == 'invalid':
            invalid += 1
        else:
            unknown += 1
        db.execute('INSERT OR REPLACE INTO aggregates VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (*group, n, invalid, unknown, str(total),
                    str(minimum) if minimum is not None else None,
                    str(maximum) if maximum is not None else None, min_time, max_time))

    def advance(self, job_id, fetch, *, source_fingerprint, max_calls=20,
                max_elapsed_seconds=30, retry_failed=False):
        positive(max_calls, 'max_calls')
        positive(max_elapsed_seconds, 'max_elapsed_seconds')
        # Validate IDs before using them as file names.
        if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in '0123456789abcdef' for c in job_id):
            raise ValueError('Invalid job ID')
        lock_path = self.root / (job_id + '.lock')
        with lock_path.open('a') as lock:
            lock_path.chmod(0o600)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError('Query is already advancing') from error
            return self._advance(job_id, fetch, source_fingerprint, max_calls,
                                 max_elapsed_seconds, retry_failed)

    def _advance(self, job_id, fetch, fingerprint, max_calls, elapsed, retry_failed):
        with self._db() as db:
            job = self._job(db, job_id)
            plan = QueryPlan.restore(json.loads(job['plan']))
            if fingerprint != plan.source_fingerprint:
                raise ValueError('Query source fingerprint mismatch')
            if job['state'] in {'succeeded', 'cancelled', 'budget_exhausted'} or (job['state'] == 'failed' and not retry_failed):
                return self.summary(job_id)
            db.execute("UPDATE jobs SET state='running',error=NULL,failure=NULL WHERE id=?", (job_id,))
        deadline = time.monotonic() + elapsed
        for _ in range(max_calls):
            if time.monotonic() >= deadline:
                break
            with self._db() as db:
                job = self._job(db, job_id)
                if job['state'] == 'cancelled':
                    return self.summary(job_id)
                row = db.execute("SELECT * FROM shards WHERE job=? AND state!='done' ORDER BY idx LIMIT 1", (job_id,)).fetchone()
                if row is None:
                    break
                if job['source_calls'] >= job['max_calls']:
                    db.execute("UPDATE jobs SET state='budget_exhausted' WHERE id=?", (job_id,))
                else:
                    db.execute('UPDATE jobs SET source_calls=source_calls+1 WHERE id=?', (job_id,))
            if job['source_calls'] >= job['max_calls']:
                return self.summary(job_id)
            shard = plan.shards[row['idx']]
            stage = 'source_fetch'
            try:
                page = fetch(shard, row['cursor'], max(0.001, deadline - time.monotonic()))
                if time.monotonic() > deadline:
                    raise TimeoutError('Source request exceeded advance deadline; remote cancellation is unverified')
                stage = 'page_validation'
                points = self._page(page, shard)
                with self._db() as db:
                    if self._job(db, job_id)['state'] == 'cancelled':
                        return self.summary(job_id)
                    stage = 'page_commit'
                    if page.next_cursor is not None:
                        exists = db.execute('SELECT 1 FROM cursors WHERE job=? AND idx=? AND cursor=?',
                                            (job_id, shard.index, page.next_cursor)).fetchone()
                        if exists:
                            raise ValueError('Source continuation cursor repeated')
                        db.execute('INSERT INTO cursors VALUES(?,?,?)', (job_id, shard.index, page.next_cursor))
                    for point in points:
                        self._insert(db, job_id, point)
                    db.execute('UPDATE shards SET state=?,cursor=?,coverage=? WHERE job=? AND idx=?',
                               ('done' if page.next_cursor is None else 'pending', page.next_cursor,
                                int(bool(row['coverage']) and page.coverage_verified), job_id, shard.index))
            except Exception as error:
                with self._db() as db:
                    # Do not persist source exception text: it may contain records or credentials.
                    if self._job(db, job_id)['state'] != 'cancelled':
                        failure = {'reason': type(error).__name__, 'stage': stage,
                                   'source_access_attempted': True, 'source_outcome': 'unknown' if stage == 'source_fetch' else 'response_received',
                                   'remote_cancellation_confirmed': False, 'explicit_retry_required': True,
                                   'shard_index': shard.index}
                        db.execute("UPDATE jobs SET state='failed',error=?,failure=? WHERE id=?",
                                   (type(error).__name__, json.dumps(failure), job_id))
                return self.summary(job_id)
        with self._db() as db:
            remaining = db.execute("SELECT count(*) FROM shards WHERE job=? AND state!='done'", (job_id,)).fetchone()[0]
            current = self._job(db, job_id)
            state = 'succeeded' if remaining == 0 else ('budget_exhausted' if current['source_calls'] >= current['max_calls'] else 'paused')
            db.execute("UPDATE jobs SET state=? WHERE id=? AND state!='cancelled'", (state, job_id))
        return self.summary(job_id)

    def summary(self, job_id, *, aggregate_limit=100, aggregate_cursor=None):
        positive(aggregate_limit, 'aggregate_limit')
        if aggregate_limit > 1000:
            raise ValueError('Aggregate page limit must be at most 1000')
        after = None
        if aggregate_cursor is not None:
            try:
                if not isinstance(aggregate_cursor, str) or len(aggregate_cursor) > 8192:
                    raise ValueError('Invalid aggregate cursor size')
                owner, series, unit = json.loads(base64.b64decode(aggregate_cursor, altchars=b'-_', validate=True))
                if owner != job_id or not isinstance(series, str) or not isinstance(unit, str):
                    raise ValueError('Invalid aggregate cursor owner')
                after = (series, unit)
            except (ValueError, TypeError) as error:
                raise ValueError('Invalid aggregate cursor') from error
        with self._db() as db:
            job = self._job(db, job_id)
            counts = db.execute("SELECT count(*),sum(state='done'),min(coverage) FROM shards WHERE job=?", (job_id,)).fetchone()
            point_count = db.execute('SELECT count(*) FROM points WHERE job=?', (job_id,)).fetchone()[0]
            groups = []
            aggregate_groups = db.execute('SELECT count(*) FROM aggregates WHERE job=?', (job_id,)).fetchone()[0]
            condition = ' AND (series,unit)>(?,?)' if after else ''
            parameters = (job_id, *after, aggregate_limit + 1) if after else (job_id, aggregate_limit + 1)
            group_rows = list(db.execute('SELECT * FROM aggregates WHERE job=?' + condition + ' ORDER BY series,unit LIMIT ?', parameters))
            for row in group_rows[:aggregate_limit]:
                with localcontext() as ctx:
                    ctx.prec = 50
                    mean = str(Decimal(row['total']) / row['n']) if row['n'] else None
                groups.append({'series_id': row['series'], 'unit': row['unit'], 'count': row['n'],
                               'invalid_count': row['invalid'], 'unknown_count': row['unknown'],
                               'sum': row['total'], 'min': row['minimum'], 'max': row['maximum'], 'mean': mean,
                               'min_time': row['min_time'], 'max_time': row['max_time']})
            next_group_cursor = None
            if len(group_rows) > aggregate_limit:
                last = group_rows[aggregate_limit - 1]
                next_group_cursor = base64.urlsafe_b64encode(
                    json.dumps([job_id, last['series'], last['unit']]).encode()).decode()
            return {'job_id': job_id, 'state': job['state'], 'source_calls': job['source_calls'],
                    'max_source_calls': job['max_calls'], 'error': job['error'],
                    'failure': json.loads(job['failure']) if job['failure'] else None,
                    'completed_shards': counts[1], 'total_shards': counts[0], 'point_count': point_count,
                    'data_coverage': 'verified' if counts[1] == counts[0] and counts[2] else 'unknown',
                    'aggregate_groups': aggregate_groups,
                    'next_aggregate_cursor': next_group_cursor,
                    'aggregates': groups, 'aggregate_scope': 'committed_points_with_explicit_valid_quality',
                    'transaction_snapshot_verified': False}

    def cancel(self, job_id):
        with self._db() as db:
            job = self._job(db, job_id)
            if job['state'] != 'succeeded':
                db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job_id,))
        return self.summary(job_id)

    @staticmethod
    def _cursor(job_id, seq):
        return base64.urlsafe_b64encode(json.dumps([job_id, seq]).encode()).decode()

    def read(self, job_id, *, cursor=None, limit=100):
        positive(limit, 'limit')
        if limit > 1000:
            raise ValueError('Result limit must be at most 1000')
        seq = 0
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 512:
                    raise ValueError('Invalid cursor size')
                owner, seq = json.loads(base64.b64decode(cursor, altchars=b'-_', validate=True))
                if owner != job_id or type(seq) is not int or seq < 0:
                    raise ValueError('Invalid result cursor owner or sequence')
            except (ValueError, TypeError) as error:
                raise ValueError('Invalid result cursor') from error
        with self._db() as db:
            job = self._job(db, job_id)
            # Keyset pagination stays stable as new series arrive; no deep OFFSET scans.
            rows = list(db.execute('SELECT seq,series,time,value,unit,quality,source_metadata FROM points WHERE job=? AND seq>? ORDER BY seq LIMIT ?',
                                   (job_id, seq, limit + 1)))
            selected = []
            size = 0
            for row in rows[:limit]:
                item = {k: row[k] for k in ('series', 'time', 'value', 'unit', 'quality')}
                item['source_metadata']=json.loads(row['source_metadata'])
                item_size = len(json.dumps(item).encode())
                if size + item_size > self.max_page_bytes:
                    break
                selected.append(item)
                size += item_size
            if rows and not selected:
                raise ValueError('A stored record exceeds the current read byte budget')
            last = rows[len(selected) - 1]['seq'] if selected else seq
            has_more = len(rows) > len(selected)
            can_grow = job['state'] not in {'succeeded', 'cancelled'}
            return {'job_id': job_id, 'state': job['state'], 'points': selected,
                    'next_cursor': self._cursor(job_id, last) if has_more or can_grow else None,
                    'partial': job['state'] != 'succeeded'}

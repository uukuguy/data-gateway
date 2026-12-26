"""Durable source-page execution; no production protocol or quality inference."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import timezone
from decimal import Decimal, InvalidOperation, localcontext
import base64
from contextvars import ContextVar
import fcntl
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from .planning import QueryPlan, aware, positive

current_attempt_id = ContextVar('national_measurement_attempt_id', default=None)


def query_start(state, explicit_retry):
    """An interrupted dispatch is not a request to reissue the read."""
    return state in ('queued', 'paused') or (state == 'failed' and explicit_retry is True)


def query_after_commit(pending, exhausted, stop):
    """A complete result wins over simultaneous exhaustion at the last page."""
    if not pending:
        return 'succeeded'
    if exhausted:
        return 'budget_exhausted'
    return 'paused' if stop else 'running'


def next_reservation(used, budget):
    """Return the exact count to persist before dispatch, or refuse the debit."""
    if type(used) is not int or type(budget) is not int or used < 0 or budget < 0:
        raise ValueError('Invalid source reservation counters')
    return used + 1 if used < budget else None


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
    evidence_id: str | None = None
    evidence_sha256: str | None = None


class QueryEngine:
    def __init__(self, root, *, max_page_rows=1000, max_page_bytes=2_097_152):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.max_page_rows = positive(max_page_rows, 'max_page_rows')
        self.max_page_bytes = positive(max_page_bytes, 'max_page_bytes')
        self.path = self.root / 'queries.sqlite3'
        self._last_plan = None
        self._page_agg_buffer = None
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
                CREATE INDEX IF NOT EXISTS pending_shards ON shards(job,idx) WHERE state!='done';
                CREATE TABLE IF NOT EXISTS cursors(
                    job TEXT, idx INTEGER, cursor TEXT, PRIMARY KEY(job,idx,cursor));
                CREATE TABLE IF NOT EXISTS attempts(
                    id TEXT PRIMARY KEY, job TEXT NOT NULL, shard INTEGER NOT NULL,
                    cursor TEXT, state TEXT NOT NULL, created REAL NOT NULL,
                    updated REAL NOT NULL, evidence_id TEXT, evidence_sha256 TEXT, error TEXT);
                CREATE INDEX IF NOT EXISTS attempts_by_job ON attempts(job,created);
                CREATE TABLE IF NOT EXISTS points(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    job TEXT, series TEXT, time TEXT, value TEXT, unit TEXT, quality TEXT, source_metadata TEXT NOT NULL DEFAULT '{}',
                    UNIQUE(job,series,time));
                CREATE INDEX IF NOT EXISTS result_pages ON points(job,seq);
                CREATE TABLE IF NOT EXISTS aggregates(
                    job TEXT, series TEXT, unit TEXT, n INTEGER, invalid INTEGER, unknown INTEGER,
                    total TEXT, minimum TEXT, maximum TEXT, min_time TEXT, max_time TEXT, PRIMARY KEY(job,series,unit));
                CREATE TABLE IF NOT EXISTS evidence_dir_stats(
                    job TEXT PRIMARY KEY, dir_mtime_ns INTEGER NOT NULL, total_bytes INTEGER NOT NULL,
                    has_uncommitted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS shard_bindings(
                    job TEXT NOT NULL, idx INTEGER NOT NULL, evidence_id TEXT NOT NULL,
                    evidence_sha256 TEXT NOT NULL, observed_objects TEXT NOT NULL, PRIMARY KEY(job,idx));
            ''')
            if 'source_metadata' not in {r[1] for r in db.execute('PRAGMA table_info(points)')}:
                db.execute("ALTER TABLE points ADD COLUMN source_metadata TEXT NOT NULL DEFAULT '{}' ")
            shard_columns = {r[1] for r in db.execute('PRAGMA table_info(shards)')}
            if 'evidence_id' not in shard_columns:
                db.execute('ALTER TABLE shards ADD COLUMN evidence_id TEXT')
            if 'evidence_sha256' not in shard_columns:
                db.execute('ALTER TABLE shards ADD COLUMN evidence_sha256 TEXT')
        self.path.chmod(0o600)
        self._recover_interrupted()

    def _recover_interrupted(self):
        # A live worker holds the per-job lock across its source request.
        with self._db() as db:
            jobs = [row['id'] for row in db.execute("SELECT id FROM jobs WHERE state='running'")]
        for job_id in jobs:
            if len(job_id) != 32 or any(c not in '0123456789abcdef' for c in job_id):
                continue
            lock_path = self.root / (job_id + '.lock')
            with lock_path.open('a') as lock:
                lock_path.chmod(0o600)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                self._mark_interrupted(job_id)

    def _mark_interrupted(self, job_id):
        failure = {'reason': 'process_interrupted_outcome_unknown',
                   'source_outcome': 'unknown', 'remote_cancellation_confirmed': False,
                   'explicit_retry_required': True}
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            job = self._progress(db, job_id)
            if job['state'] != 'running':
                return
            last = db.execute("SELECT state FROM attempts WHERE job=? ORDER BY rowid DESC LIMIT 1",
                              (job_id,)).fetchone()
            if (last is None and job['source_calls'] == 0) or (last and last['state'] in {'reserved', 'not_dispatched', 'committed'}):
                # No new request could have left the dispatcher. Preserve the
                # charged reservation and the last atomically committed cursor.
                pending = db.execute("SELECT 1 FROM shards WHERE job=? AND state!='done' LIMIT 1",
                                     (job_id,)).fetchone()
                db.execute("UPDATE attempts SET state='not_dispatched',updated=? WHERE job=? AND state='reserved'",
                           (time.time(), job_id))
                state = query_after_commit(pending is not None, job['source_calls'] >= job['max_calls'], True)
                db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job_id))
                return
            db.execute("UPDATE jobs SET state='failed', error=?, failure=? WHERE id=? AND state='running'",
                       (failure['reason'], json.dumps(failure), job_id))
            db.execute("UPDATE attempts SET state='unknown',updated=?,error=? WHERE job=? AND state IN ('reserved','dispatched')",
                       (time.time(), failure['reason'], job_id))

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def _db(self):
        with closing(self._connect()) as db, db:
            yield db

    @staticmethod
    def _job(db, job_id):
        row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown job')
        return row

    @staticmethod
    def _progress(db, job_id):
        row = db.execute('SELECT state,source_calls,max_calls,error,failure FROM jobs WHERE id=?',
                         (job_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown job')
        return row

    def restored_plan(self, job):
        # One immutable entry per engine. Compare the complete on-disk value,
        # never just an id or a fingerprint embedded in the document.
        raw = job['plan']
        cached = self._last_plan
        if cached is not None and cached[0] == job['id'] and cached[1] == raw:
            return cached[2]
        plan = QueryPlan.restore(json.loads(raw))
        if len(raw) <= 1_048_576:
            self._last_plan = (job['id'], raw, plan)
        return plan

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
        if (page.evidence_id is None) != (page.evidence_sha256 is None):
            raise ValueError('Evidence identity and digest must be supplied together')
        if page.evidence_id is not None and (not isinstance(page.evidence_id, str)
                or not isinstance(page.evidence_sha256, str)
                or not re.fullmatch(r'[0-9]+-[0-9a-f]{32}', page.evidence_id)
                or not re.fullmatch(r'[0-9a-f]{64}', page.evidence_sha256)):
            raise ValueError('Invalid evidence identity or digest')
        points = [self._normalize(p, shard) for p in page.points]
        normalized_bytes = len(json.dumps([asdict(p) for p in points]).encode())
        if max(page.response_bytes, normalized_bytes) > self.max_page_bytes:
            raise ValueError('Source page exceeds response byte budget')
        return points

    @staticmethod
    def _load_aggregate_group(db, group):
        old = db.execute('SELECT * FROM aggregates WHERE job=? AND series=? AND unit=?', group).fetchone()
        return {
            'n': old['n'] if old else 0,
            'invalid': old['invalid'] if old else 0,
            'unknown': old['unknown'] if old else 0,
            'total': Decimal(old['total']) if old else Decimal(0),
            'minimum': Decimal(old['minimum']) if old and old['minimum'] is not None else None,
            'maximum': Decimal(old['maximum']) if old and old['maximum'] is not None else None,
            'min_time': old['min_time'] if old else None,
            'max_time': old['max_time'] if old else None,
        }

    @staticmethod
    def _accumulate_point(agg, point):
        if point.quality == 'valid':
            value = Decimal(point.value)
            # 100 decimal digits plus bounded exponent and practical count headroom.
            with localcontext() as ctx:
                ctx.prec = 512
                agg['total'] += value
            agg['n'] += 1
            if agg['minimum'] is None or value < agg['minimum'] or (value == agg['minimum'] and point.time < agg['min_time']):
                agg['minimum'], agg['min_time'] = value, point.time
            if agg['maximum'] is None or value > agg['maximum'] or (value == agg['maximum'] and point.time < agg['max_time']):
                agg['maximum'], agg['max_time'] = value, point.time
        elif point.quality == 'invalid':
            agg['invalid'] += 1
        else:
            agg['unknown'] += 1

    @staticmethod
    def _write_aggregate_group(db, group, agg):
        db.execute('INSERT OR REPLACE INTO aggregates VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (*group, agg['n'], agg['invalid'], agg['unknown'], str(agg['total']),
                    str(agg['minimum']) if agg['minimum'] is not None else None,
                    str(agg['maximum']) if agg['maximum'] is not None else None,
                    agg['min_time'], agg['max_time']))

    def _flush_aggregates(self, db):
        if not self._page_agg_buffer:
            return
        for group, agg in self._page_agg_buffer.items():
            self._write_aggregate_group(db, group, agg)
        self._page_agg_buffer.clear()

    def _insert(self, db, job_id, point):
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
        if self._page_agg_buffer is not None:
            agg = self._page_agg_buffer.get(group)
            if agg is None:
                agg = self._load_aggregate_group(db, group)
                self._page_agg_buffer[group] = agg
            self._accumulate_point(agg, point)
        else:
            agg = self._load_aggregate_group(db, group)
            self._accumulate_point(agg, point)
            self._write_aggregate_group(db, group, agg)

    def advance(self, job_id, fetch, *, source_fingerprint, max_calls=20,
                max_elapsed_seconds=30, retry_failed=False, state_only=False):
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
            # The lock establishes that an earlier running state has no owner.
            self._mark_interrupted(job_id)
            # Keep one connection per locked advance, never a transaction across I/O.
            # Reservation, dispatch, evidence and page commit retain separate commits.
            with closing(self._connect()) as connection:
                self._advance_on(connection, job_id, fetch, source_fingerprint, max_calls,
                                 max_elapsed_seconds, retry_failed)
                if state_only:
                    return {'state': self._progress(connection, job_id)['state']}
            return self.summary(job_id)

    @staticmethod
    def _dispatch(connection, job_id, attempt_id):
        # A committed dispatch is in flight. Cancellation before it wins the CAS.
        with connection as db:
            changed = db.execute(
                """UPDATE attempts SET state='dispatched',updated=?
                   WHERE id=? AND job=? AND state='reserved'
                   AND EXISTS (SELECT 1 FROM jobs WHERE id=? AND state='running')""",
                (time.time(), attempt_id, job_id, job_id),
            ).rowcount
        return changed == 1

    def _advance_on(self, connection, job_id, fetch, fingerprint, max_calls, elapsed, retry_failed):
        deadline = time.monotonic() + elapsed
        for index in range(max_calls):
            with connection as db:
                db.execute('BEGIN IMMEDIATE')
                if index == 0:
                    job = self._job(db, job_id)
                    plan = self.restored_plan(job)
                    if fingerprint != plan.source_fingerprint:
                        raise ValueError('Query source fingerprint mismatch')
                    if not query_start(job['state'], retry_failed):
                        return
                else:
                    job = self._progress(db, job_id)
                    if job['state'] != 'running':
                        return
                if time.monotonic() >= deadline:
                    if index:
                        db.execute("UPDATE jobs SET state='paused' WHERE id=?", (job_id,))
                    return
                row = db.execute("SELECT * FROM shards WHERE job=? AND state!='done' ORDER BY idx LIMIT 1", (job_id,)).fetchone()
                if row is None:
                    db.execute("UPDATE jobs SET state='succeeded' WHERE id=?", (job_id,))
                    return
                charged = next_reservation(job['source_calls'], job['max_calls'])
                if charged is None:
                    db.execute("UPDATE jobs SET state='budget_exhausted' WHERE id=?", (job_id,))
                    return
                # Enter running and charge the reservation atomically. There is
                # no persisted running state without an attempt for this page.
                db.execute("UPDATE jobs SET state='running',source_calls=?,error=NULL,failure=NULL WHERE id=?",
                           (charged, job_id))
                attempt_id = uuid.uuid4().hex
                now = time.time()
                db.execute('INSERT INTO attempts(id,job,shard,cursor,state,created,updated) VALUES(?,?,?,?,?,?,?)',
                           (attempt_id, job_id, row['idx'], row['cursor'], 'reserved', now, now))
            shard = plan.shards[row['idx']]
            stage = 'source_fetch'
            try:
                if not self._dispatch(connection, job_id, attempt_id):
                    return
                token=current_attempt_id.set(attempt_id)
                try:
                    page = fetch(shard, row['cursor'], max(0.001, deadline - time.monotonic()))
                finally:
                    current_attempt_id.reset(token)
                with connection as db:
                    db.execute('UPDATE attempts SET evidence_id=?,evidence_sha256=?,updated=? WHERE id=?',
                               (page.evidence_id,page.evidence_sha256,time.time(),attempt_id))
                if time.monotonic() > deadline:
                    raise TimeoutError('Source request exceeded advance deadline; remote cancellation is unverified')
                stage = 'page_validation'
                points = self._page(page, shard)
                with connection as db:
                    db.execute('BEGIN IMMEDIATE')
                    if self._progress(db, job_id)['state'] == 'cancelled':
                        db.execute("UPDATE attempts SET state='cancelled',updated=? WHERE id=?",(time.time(),attempt_id))
                        return
                    stage = 'page_commit'
                    if page.next_cursor is not None:
                        exists = db.execute('SELECT 1 FROM cursors WHERE job=? AND idx=? AND cursor=?',
                                            (job_id, shard.index, page.next_cursor)).fetchone()
                        if exists:
                            raise ValueError('Source continuation cursor repeated')
                        db.execute('INSERT INTO cursors VALUES(?,?,?)', (job_id, shard.index, page.next_cursor))
                    self._page_agg_buffer = {}
                    try:
                        for point in points:
                            self._insert(db, job_id, point)
                        self._flush_aggregates(db)
                    finally:
                        self._page_agg_buffer = None
                    if page.evidence_id and page.evidence_sha256 and page.next_cursor is None and row['cursor'] is None:
                        observed_objects = sorted({
                            str(point.source_metadata['object_id'])
                            for point in points
                            if point.quality == 'valid'
                            and isinstance(point.source_metadata, dict)
                            and point.source_metadata.get('object_id') is not None
                        })
                        db.execute(
                            'INSERT OR REPLACE INTO shard_bindings(job,idx,evidence_id,evidence_sha256,observed_objects) VALUES(?,?,?,?,?)',
                            (job_id, shard.index, page.evidence_id, page.evidence_sha256, json.dumps(observed_objects)),
                        )
                    db.execute('UPDATE shards SET state=?,cursor=?,coverage=?,evidence_id=?,evidence_sha256=? WHERE job=? AND idx=?',
                               ('done' if page.next_cursor is None else 'pending', page.next_cursor,
                                int(bool(row['coverage']) and page.coverage_verified), page.evidence_id,
                                page.evidence_sha256, job_id, shard.index))
                    db.execute("UPDATE attempts SET state='committed',updated=?,evidence_id=?,evidence_sha256=? WHERE id=?",
                               (time.time(),page.evidence_id,page.evidence_sha256,attempt_id))
                    # The cursor and its externally visible state are one commit.
                    pending = db.execute(
                        "SELECT 1 FROM shards WHERE job=? AND state!='done' LIMIT 1", (job_id,)).fetchone()
                    state = query_after_commit(pending is not None, charged >= job['max_calls'],
                                               index + 1 == max_calls or time.monotonic() >= deadline)
                    if state == 'running':
                        continue
                    db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job_id))
                    return
            except Exception as error:
                with connection as db:
                    db.execute('BEGIN IMMEDIATE')
                    # Do not persist source exception text: it may contain records or credentials.
                    if self._progress(db, job_id)['state'] != 'cancelled':
                        failure = {'reason': type(error).__name__, 'stage': stage,
                                   'source_access_attempted': True, 'source_outcome': 'unknown' if stage == 'source_fetch' else 'response_received',
                                   'remote_cancellation_confirmed': False, 'explicit_retry_required': True,
                                   'shard_index': shard.index}
                        db.execute("UPDATE jobs SET state='failed',error=?,failure=? WHERE id=?",
                                   (type(error).__name__, json.dumps(failure), job_id))
                    db.execute("UPDATE attempts SET state=?,updated=?,error=? WHERE id=?",
                               ('unknown' if stage == 'source_fetch' else 'failed',time.time(),type(error).__name__,attempt_id))
                return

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
            job = self._progress(db, job_id)
            counts = db.execute("SELECT count(*),sum(state='done'),min(coverage) FROM shards WHERE job=?", (job_id,)).fetchone()
            point_count = db.execute('SELECT count(*) FROM points WHERE job=?', (job_id,)).fetchone()[0]
            evidence_count = db.execute("SELECT count(*) FROM shards WHERE job=? AND state='done' AND evidence_id IS NOT NULL", (job_id,)).fetchone()[0]
            attempt_rows = db.execute('SELECT id,shard,cursor,state,created,updated,evidence_id,evidence_sha256,error FROM attempts WHERE job=? ORDER BY rowid DESC LIMIT 21',(job_id,)).fetchall()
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
                    'committed_evidence_pages': evidence_count,
                    'recent_attempts': [dict(row) for row in attempt_rows[:20]],
                    'attempts_truncated': len(attempt_rows)>20,
                    'data_coverage': 'verified' if counts[1] == counts[0] and counts[2] else 'unknown',
                    'aggregate_groups': aggregate_groups,
                    'next_aggregate_cursor': next_group_cursor,
                    'aggregates': groups, 'aggregate_scope': 'committed_points_with_explicit_valid_quality',
                    'transaction_snapshot_verified': False}

    def cancel(self, job_id):
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            job = self._progress(db, job_id)
            if job['state'] != 'succeeded':
                db.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job_id,))
                db.execute("UPDATE attempts SET state='not_dispatched',updated=? WHERE job=? AND state='reserved'", (time.time(), job_id))
                db.execute("UPDATE attempts SET state='unknown',updated=?,error='cancelled_remote_outcome_unknown' WHERE job=? AND state='dispatched'", (time.time(), job_id))
        return self.summary(job_id)

    @staticmethod
    def _cursor(job_id, seq):
        return base64.urlsafe_b64encode(json.dumps([job_id, seq]).encode()).decode()

    def read(self, job_id, *, cursor=None, limit=100):
        positive(limit, 'limit')
        if limit > 5000:
            raise ValueError('Result limit must be at most 5000')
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
            job = self._progress(db, job_id)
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

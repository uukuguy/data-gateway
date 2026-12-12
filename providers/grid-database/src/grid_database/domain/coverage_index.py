"""Local evidence index, separate from read-only business databases and result-cache expiry."""
from contextlib import closing
import hashlib
import json
import sqlite3
import time

from data_gateway.contracts import gap
from data_gateway.source_errors import SourceError


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,default=str).encode()).hexdigest()


def source_revision(gateway):
    """Scope metric references, daily reports and indexed evidence to the same inputs."""
    def identity(backend):
        if backend is None:
            return None
        return {'source': backend.source_id, 'snapshot': backend.snapshot_id,
                'driver': backend.driver.cache_identity(), 'binding': backend.binding,
                'origin': backend.origin}

    return fingerprint({'data': identity(gateway.database),
                        'metadata': identity(gateway.metadata_database),
                        'mappings': [m.model_dump(mode='json') for m in gateway.catalog.settings.database_series]})


def check_source_revision(gateway, expected):
    if source_revision(gateway) != expected:
        raise SourceError('source_changed',
                          'Source changed. Rediscover metrics and restart the entire request.')


def assess_window(response):
    """Interpret a single observation without changing its persisted payload."""
    data = response.get('data') or {}
    sources = data.get('sources')
    scanned = (response.get('status') == 'ok' and data.get('scan_complete') is True
               and not data.get('missing_tables'))
    # A missing list in older evidence cannot establish an empty observation.
    if not isinstance(sources, list):
        return dict(scan_complete=scanned, sample_status='unverified',
                    reported_sources=None, complete_sources=None)
    coverage = [source.get('coverage') or {} for source in sources]
    complete = sum(c.get('complete') is True and not c.get('reason') for c in coverage)
    if not scanned or any(c.get('reason') or type(c.get('complete')) is not bool for c in coverage):
        status = 'unverified'
    elif not sources:
        status = 'no_records'
    elif complete == len(sources):
        status = 'complete'
    else:
        status = 'incomplete'
    return dict(scan_complete=scanned, sample_status=status,
                reported_sources=len(sources), complete_sources=complete)


def _invalid_index():
    return SourceError('coverage_index_invalid',
                       'Coverage index or observation is invalid. Preserve receipts and repair the index.',
                       recovery='repair_index')


class CoverageIndex:
    def __init__(self,path):self.path=path

    @classmethod
    def for_cache(cls, cache):
        path = cache.configured_path
        return cls(path.with_name(path.stem + '.coverage.sqlite')) if path is not None else None

    def _connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=5)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS coverage (id TEXT PRIMARY KEY, revision TEXT, metric TEXT, start TEXT, end TEXT, observed REAL, size INTEGER, payload TEXT)')
            db.execute('CREATE INDEX IF NOT EXISTS coverage_lookup ON coverage(revision,metric,start,id)')
        except sqlite3.Error:
            db.close()
            raise
        return db

    def put(self,revision,metric,start,end,response, *, observed_at=None, observation_ref=None):
        payload=json.dumps({'observation_ref':observation_ref,'metric_ref':metric,'start_time':start,'end_time':end,'result':response},ensure_ascii=False)
        size=len(payload.encode())
        if size>2_000_000:return False
        key=fingerprint([revision,metric,start,end])
        observed = time.time() if observed_at is None else observed_at
        with closing(self._connect()) as db, db:
            # Multiple processes can finish their batches out of observation order.
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT observed FROM coverage WHERE id=?', (key,)).fetchone()
            if current and current[0] > observed:
                return False
            db.execute('INSERT OR REPLACE INTO coverage VALUES (?,?,?,?,?,?,?,?)',
                (key,revision,fingerprint(metric),start,end,observed,size,payload))
            while True:
                count,total=db.execute('SELECT COUNT(*),COALESCE(SUM(size),0) FROM coverage').fetchone()
                if count<=10000 and total<=50_000_000:break
                db.execute('DELETE FROM coverage WHERE id=(SELECT id FROM coverage ORDER BY observed,id LIMIT 1)')
            return db.execute('SELECT 1 FROM coverage WHERE id=?', (key,)).fetchone() is not None

    def list(self,revision,metric=None,limit=20,offset=0,expected_index_ref=None):
        if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or offset<0:
            raise ValueError('Use limit 1..100 and nonnegative offset')
        try:
            return self._read_page(revision, metric, limit, offset, expected_index_ref)
        except (OSError, sqlite3.Error) as exc:
            code = getattr(exc, 'sqlite_errorcode', 0) or 0
            if (code & 0xff) in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise _invalid_index() from None
            raise SourceError('coverage_index_unavailable',
                              'Coverage index cannot be read. Retry the same page after storage recovers.',
                              recovery='retry_same_page_after_recovery') from None

    def _read_page(self, revision, metric, limit, offset, expected_index_ref):
        where = 'revision=?'
        params = [revision]
        if metric is not None:
            where += ' AND metric=?'
            params.append(fingerprint(metric))
        order = ' ORDER BY start,metric,id'
        with closing(self._connect()) as db, db:
            # SQLite does not start a read transaction for SELECT by default.
            # Pin the selection and the page to one snapshot. INSERT OR REPLACE
            # assigns a new rowid even when the observation clock is unchanged.
            db.execute('BEGIN')
            selection = db.execute(
                'SELECT id,rowid,observed,size FROM coverage WHERE ' + where + order, params
            ).fetchall()
            index_ref = fingerprint([revision, metric, selection])
            if expected_index_ref is not None and expected_index_ref != index_ref:
                raise SourceError('coverage_index_changed',
                                  'Coverage observations or filters changed. Restart at offset 0.')
            if isinstance(metric, dict) and metric.get('revision', revision) != revision:
                raise SourceError('metric_revision_changed',
                                  'Rediscover the metric before reading coverage evidence.')
            rows = db.execute(
                'SELECT observed,payload,id FROM coverage WHERE ' + where + order + ' LIMIT ? OFFSET ?',
                [*params, limit, offset]).fetchall()
        total = len(selection)
        entries = [self._decode(observed, payload, key, revision) for observed, payload, key in rows]
        return {'entries':entries, 'index_ref':index_ref, 'total_entries':total,
                'next_offset':offset+limit if offset+limit<total else None,'source_revision':revision,
                'whole_database_indexed':False,'live_data_revalidated':False,
                'limitations':['Persisted observations, not a current live-source check; refresh coverage to verify again',
                               'Only requested windows are indexed; capacity 10000 observations / 50 MB, oldest evidence evicted',
                               'Pass index_ref as expected_index_ref on subsequent pages to detect changed observations']}

    @staticmethod
    def _decode(observed, payload, key, revision):
        try:
            entry = json.loads(payload)
            if fingerprint([revision, entry['metric_ref'], entry['start_time'], entry['end_time']]) != key:
                raise _invalid_index()
            entry['observed_at_epoch'] = observed
            identity = entry.setdefault('observation_ref', None)
            if identity is not None and (not isinstance(identity, str) or not identity):
                raise _invalid_index()
            response = entry['result']
            if response['status'] not in ('ok', 'partial') or not isinstance(response['data'], dict):
                raise _invalid_index()
            # Preserve the stored observation, correcting only its legacy interpretation on read.
            data = response['data']
            if data.get('missing_tables') and data.get('scan_complete') is True:
                entry['legacy_scan_flag_corrected'] = True
                data['scan_complete'] = False
                response['status'] = 'partial'
                response.setdefault('gaps', []).append(gap(
                    'missing_annual_partition', 'Stored observation omitted annual partitions.',
                    missing_tables=data['missing_tables']))
            entry['assessment'] = assess_window(response)
            return entry
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            # Malformed persisted data must not be reported as invalid caller arguments.
            raise _invalid_index() from None

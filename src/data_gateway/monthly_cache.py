"""Monthly native-sample reuse. Coverage means fetched interval, not valid-data coverage."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import time

from .contracts import CHINA, parse_time
from .measurement import SourceError
from .diagnostics import span
from .statistics import bucket_start, bucket_end, normalize_points


class MonthlySamples:
    def __init__(self, cache, limits, identity, start, end, mode, request_id, fetch, timeout):
        self.cache, self.limits, self.fetch = cache, limits, fetch
        self.start, self.end, self.mode = start, end, mode
        self.request_id = request_id
        self.deadline = time.monotonic() + timeout
        self.months = []
        self.source_ids = []
        self.oldest = None
        self.hit = False
        self.reused = 0
        self.fetched = 0
        self.persisted = True
        digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        self.operation_lock = cache.operation_lock(digest)
        self.windows = []
        cursor = bucket_start(start, 'month')
        while cursor < end:
            stop = bucket_end(cursor, 'month')
            key = hashlib.sha256(json.dumps({'format': 'monthly-native-v1', **identity,
                                            'month': cursor.isoformat()}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            self.windows.append((key, cursor, max(start, cursor), min(end, stop)))
            cursor = stop

    def batches(self):
        enabled = self.mode != 'bypass' and self.limits.cache_entries > 0 and self.limits.cache_ttl_seconds != 0
        # Serialize monthly read/extend/refresh in this gateway process. Source IO
        # has a shared deadline; waiting also consumes that deadline.
        with span('cache.wait'):
            if not self.operation_lock.acquire(timeout=max(0, self.deadline - time.monotonic())):
                raise SourceError('source_timeout', 'Timed out waiting for monthly cache')
        try:
            if enabled and self.mode == 'refresh':
                for key, *_ in self.windows:
                    with self.cache.guard():
                        self.cache._remove(key)
            for key, month, start, end in self.windows:
                if time.monotonic() >= self.deadline:
                    raise SourceError('source_timeout', 'Monthly query time budget exceeded')
                ttl = self.limits.cache_ttl_seconds
                with span('cache.lookup') as cache_details, self.cache.guard():
                    cached = self.cache._read(key, self.limits.cache_entries, self.limits.cache_max_bytes) if enabled else None
                    cache_details['entry_found'] = bool(cached)
                    cache_details['mode'] = self.mode
                    cache_details['key'] = key
                with span('cache.merge'):
                    segments = cached[0]['segments'] if cached else []
                    now = self.cache.effective_now()
                    segments = [s for s in segments if ttl is None or now - s['acquired'] < ttl]
                    relevant = [s for s in segments if parse_time(s['start']) < end and parse_time(s['end']) > start]
                    missing, cursor = [], start
                    for segment in sorted(relevant, key=lambda s: parse_time(s['start'])):
                        left, right = parse_time(segment['start']), parse_time(segment['end'])
                        if left > cursor:
                            missing.append((cursor, min(left, end)))
                        cursor = max(cursor, right)
                    if cursor < end:
                        missing.append((cursor, end))
                reused = bool(relevant)
                self.reused += int(reused)
                self.fetched += len(missing)
                used = list(relevant)
                for left, right in missing:
                    rows = []
                    for batch in self.fetch(left, right, max(0, self.deadline - time.monotonic())):
                        rows.extend(batch)
                    segment = {'start': left.astimezone(CHINA).isoformat(), 'end': right.astimezone(CHINA).isoformat(),
                               'points': rows, 'acquired': self.cache.effective_now(), 'request_id': self.request_id}
                    used.append(segment)
                    # Do not retain an entirely unavailable interval.
                    if any(p['valid'] for p in rows):
                        segments.append(segment)
                with span('cache.write'):
                    retained = False
                    if enabled and segments:
                        remaining = None if ttl is None else max(0, ttl - (self.cache.effective_now() - min(s['acquired'] for s in segments)))
                        if not missing and cached:
                            retained = True
                            if cached[2] is not None and ttl is not None and cached[2] > ttl:
                                with self.cache.guard():
                                    self.cache._set_ttl(key, ttl)
                        else:
                            with self.cache.guard():
                                retained = self.cache._store(key, {'segments': segments}, remaining,
                                                            self.limits.cache_entries, self.limits.cache_max_bytes)
                self.persisted &= retained
                with span('statistics.normalize'):
                    rows = normalize_points([p for s in used for p in s['points']], start, end)
                for segment in used:
                    acquired = segment['acquired']
                    self.oldest = acquired if self.oldest is None else min(self.oldest, acquired)
                    if segment['request_id'] not in self.source_ids:
                        self.source_ids.append(segment['request_id'])
                self.months.append({'month': month.strftime('%Y-%m'), 'window_start': start.isoformat(),
                                    'window_end': end.isoformat(), 'reused': reused,
                                    'fetched_intervals': len(missing), 'stored': retained})
                yield rows
            self.hit = self.fetched == 0 and self.reused > 0
        finally:
            self.operation_lock.release()

    def metadata(self):
        ttl = self.limits.cache_ttl_seconds if self.persisted else 0
        acquired = self.oldest or self.cache.effective_now()
        return {'mode': self.mode, 'hit': self.hit,
                'status': 'hit' if self.hit else 'bypassed' if self.mode == 'bypass' else 'partial_hit' if self.reused else 'computed',
                'storage': self.cache.storage, 'granularity': 'month', 'reused_months': self.reused,
                'reuse_policy': 'Reuse retained overlapping raw samples; fetch only uncovered intervals. Capacity eviction or expiry can remove prior windows.',
                'hit_semantics': 'hit requires no fetched intervals; partial_hit reports reused months with additional fetching. Summary resolution does not reduce source scan.',
                'fetched_intervals': self.fetched, 'months': self.months,
                'age_seconds': max(0, round(self.cache.effective_now() - acquired, 6)), 'ttl_seconds': ttl,
                'expires_at': datetime.fromtimestamp(acquired + ttl, timezone(timedelta(hours=8))).isoformat() if ttl else None}

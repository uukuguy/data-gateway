import gc
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from data_gateway.cache import ResultCache

class CacheOperationLockTests(unittest.TestCase):
    def test_same_identity_serializes_and_other_identities_do_not_collide(self):
        cache = ResultCache()
        first = cache.operation_lock('same')
        self.assertIs(first, cache.operation_lock('same'))
        other = cache.operation_lock('different')
        first.acquire()
        try:
            self.assertTrue(other.acquire(blocking=False))
            other.release()
        finally:
            first.release()

    def test_unused_locks_are_reclaimed(self):
        cache = ResultCache()
        locks = [cache.operation_lock(str(i)) for i in range(1000)]
        self.assertEqual(len(cache.operation_locks), 1000)
        del locks
        gc.collect()
        self.assertEqual(len(cache.operation_locks), 0)

    def test_zero_entries_store_returns_false_without_hanging(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = ResultCache(Path(directory) / 'cache.sqlite3')
            self.assertFalse(cache._store('k', {'v': 1}, 60, entries=0, max_bytes=1024))
            self.assertIsNone(cache._read('k', entries=0, max_bytes=1024))
            mem = ResultCache()
            self.assertFalse(mem._store('k', {'v': 1}, 60, entries=0, max_bytes=1024))
            self.assertIsNone(mem._read('k', entries=0, max_bytes=1024))

    def test_backward_clock_jump_uses_monotonic_effective_now(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = ResultCache(Path(directory) / 'cache.sqlite3')
            with patch('data_gateway.cache.time.time', side_effect=[1000.0, 900.0]), \
                 patch('data_gateway.cache.time.monotonic', side_effect=[10.0, 75.0]):
                self.assertTrue(cache._store('k', {'v': 1}, 60, entries=4, max_bytes=1024))
                self.assertIsNone(cache._read('k', entries=4, max_bytes=1024))

    def test_monthly_samples_orders_mixed_timezone_segments_chronologically(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from data_gateway.monthly_cache import MonthlySamples

        with tempfile.TemporaryDirectory() as directory:
            cache = ResultCache(Path(directory) / 'monthly.sqlite3')
            limits = SimpleNamespace(cache_entries=10, cache_ttl_seconds=3600, cache_max_bytes=1_000_000)
            utc = timezone.utc
            plus8 = timezone(timedelta(hours=8))
            identity = {'series': 'mixed-tz'}
            start = datetime(2025, 6, 1, 0, 0, tzinfo=plus8)
            end = datetime(2025, 6, 1, 10, 0, tzinfo=plus8)
            # First query populates 00:00..02:00 +08:00 (2025-05-31T16:00Z..18:00Z)
            first = MonthlySamples(cache, limits, identity, start, datetime(2025, 6, 1, 2, 0, tzinfo=plus8),
                                   'use', 'r1', lambda l, r, t: iter([[{'time': l.isoformat(), 'value': 1, 'valid': True}]]), 60)
            list(first.batches())
            # Inject an earlier-chronological-later-lexicographical UTC segment (04:00..06:00 +08:00 = 2025-05-31T20:00Z..22:00Z)
            key = first.windows[0][0]
            stored = cache._read(key, 10, 1_000_000)[0]
            stored['segments'].append({
                'start': datetime(2025, 5, 31, 20, 0, tzinfo=utc).isoformat(),
                'end': datetime(2025, 5, 31, 22, 0, tzinfo=utc).isoformat(),
                'points': [{'time': '2025-06-01T04:00:00+08:00', 'value': 2, 'valid': True}],
                'acquired': cache.effective_now(),
                'request_id': 'r2',
            })
            cache._store(key, stored, 3600, 10, 1_000_000)
            fetched_windows = []
            def fetch(left, right, timeout):
                fetched_windows.append((left.astimezone(plus8).hour, right.astimezone(plus8).hour))
                return iter([[{'time': left.isoformat(), 'value': 3, 'valid': True}]])
            second = MonthlySamples(cache, limits, identity, start, end, 'use', 'r3', fetch, 60)
            list(second.batches())
            self.assertEqual(fetched_windows, [(2, 4), (6, 10)])


def test_cache_age_does_not_shrink_when_wall_clock_recovers():
    cache = ResultCache()
    with patch('data_gateway.cache.time.time', side_effect=[1000, 900, 1001]), \
         patch('data_gateway.cache.time.monotonic', side_effect=[10, 65, 75]):
        assert cache._store('k', {'v': 1}, 60, entries=4, max_bytes=1024)
        assert cache._read('k', entries=4, max_bytes=1024)[1] == 55
        assert cache._read('k', entries=4, max_bytes=1024) is None

import gc
import unittest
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

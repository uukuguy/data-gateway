import unittest
from datetime import datetime, timedelta, timezone
from grid_database.database.aggregate_cache import _fresh, source_update_info, CACHE_VERSION

class DamengFreshnessBoundTests(unittest.TestCase):
    def test_unchanged_marker_cannot_extend_original_age(self):
        now = datetime.now(timezone.utc)
        profile = {'basis': 'dameng_exact_preprocessing', 'cache_version': CACHE_VERSION,
                   'built_at': (now - timedelta(hours=25)).isoformat(),
                   'recheck_at': (now + timedelta(hours=24)).isoformat(),
                   'months': {}, 'row_count': 2, 'change_markers': {'CREATE_TIME': '2026-01-01'}}
        self.assertFalse(_fresh(profile))
        self.assertTrue(source_update_info(profile)['cache_stale'])
        self.assertFalse(source_update_info(profile)['source_freshness_verified'])
        profile['built_at'] = (now - timedelta(hours=1)).isoformat()
        self.assertTrue(_fresh(profile))
        self.assertFalse(source_update_info(profile)['source_freshness_verified'])

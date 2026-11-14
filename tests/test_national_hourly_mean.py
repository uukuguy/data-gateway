import unittest
from epri_national_dispatch_bus.hourly_mean import summarize_hour

class HourlyMeanTests(unittest.TestCase):
    def test_mean_uses_all_minute_samples_not_first_point(self):
        points=[{'time':f'2023-01-01T00:{m:02}:00+08:00','value':str(m),'quality':'valid'} for m in range(60)]
        r=summarize_hour(points,'2023-01-01T00:00:00+08:00',1)
        self.assertEqual(r['mean'],'29.5')
        self.assertTrue(r['sample_coverage_complete'])
    def test_missing_invalid_unknown_are_not_zero_filled(self):
        points=[{'time':'2023-01-01T00:00:00+08:00','value':'10','quality':'valid'},
                {'time':'2023-01-01T00:01:00+08:00','value':'99','quality':'unknown'}]
        r=summarize_hour(points,'2023-01-01T00:00:00+08:00',1)
        self.assertEqual(r['mean'],'10')
        self.assertEqual(r['valid_count'],1)
        self.assertFalse(r['sample_coverage_complete'])
        self.assertIsNone(summarize_hour([], '2023-01-01T00:00:00+08:00',1)['mean'])
    def test_sparse_hourly_samples_cannot_be_promoted_to_mean(self):
        with self.assertRaises(ValueError):summarize_hour([], '2023-01-01T00:00:00+08:00',60)
    def test_duplicate_timestamp_rejected(self):
        p={'time':'2023-01-01T00:00:00+08:00','value':'1','quality':'valid'}
        with self.assertRaises(ValueError):summarize_hour([p,p], '2023-01-01T00:00:00+08:00',1)

import unittest
from types import SimpleNamespace
from data_gateway.cache import ResultCache
from data_gateway.coverage_report import CoverageReport

class CoverageReportTests(unittest.TestCase):
    def setUp(self):
        self.calls=0
        def sources(**kwargs):
            self.calls+=1
            if kwargs['metric_ref']=={'bad':True}:raise ValueError('bad reference')
            return {'status':'ok','data':{'sources':[],'scan_complete':True},'gaps':[],'provenance':{}}
        self.g=SimpleNamespace(database=SimpleNamespace(source_id='test',driver=SimpleNamespace(cache_identity=lambda:'v1')),
            metadata_database=None,cache=ResultCache(),discover_metric_sources=sources)
    def test_daily_persistent_reuse_and_per_item_error(self):
        service=CoverageReport(self.g)
        req=[{'metric_ref':{'id':1}},{'metric_ref':{'bad':True}}]
        a=service.query(req,'2025-01-01T00:00:00+08:00','2025-01-03T00:00:00+08:00')
        self.assertEqual(len(a['items']),4);self.assertEqual(a['items'][2]['result']['status'],'error')
        b=service.query(req[:1],'2025-01-01T00:00:00+08:00','2025-01-03T00:00:00+08:00')
        self.assertTrue(all(x['cache_hit'] for x in b['items']));self.assertEqual(self.calls,4)
    def test_budget_rejects_large_report(self):
        with self.assertRaises(ValueError):CoverageReport(self.g).query([{'metric_ref':{}}]*10,'2025-01-01T00:00:00+08:00','2025-02-01T00:00:00+08:00')

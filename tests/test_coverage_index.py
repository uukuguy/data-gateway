import tempfile
import unittest
from pathlib import Path
from data_gateway.coverage_index import CoverageIndex

class CoverageIndexTests(unittest.TestCase):
    def test_survives_reopen_and_isolates_snapshot_and_metric(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'coverage.sqlite';i=CoverageIndex(p)
            i.put('source-v1',{'id':'a'},'2025-01-01','2025-01-02',{'status':'ok','data':{'sources':[]}})
            self.assertEqual(CoverageIndex(p).list('source-v1',{'id':'a'})['entries'][0]['result']['status'],'ok')
            self.assertEqual(i.list('source-v2')['entries'],[])
            self.assertEqual(i.list('source-v1',{'id':'b'})['entries'],[])

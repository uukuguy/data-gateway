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

    def test_legacy_missing_partition_does_not_claim_a_complete_scan(self):
        with tempfile.TemporaryDirectory() as d:
            index = CoverageIndex(Path(d)/'coverage.sqlite')
            result = {'status':'ok', 'data':{'scan_complete':True, 'missing_tables':['H_2023'], 'sources':[]}}
            index.put('revision', {}, 'start', 'end', result)
            for _ in range(2):
                entry, = index.list('revision')['entries']
                self.assertTrue(entry['legacy_scan_flag_corrected'])
                self.assertFalse(entry['result']['data']['scan_complete'])
                self.assertEqual(entry['result']['status'], 'partial')
                self.assertEqual([g['reason'] for g in entry['result']['gaps']], ['missing_annual_partition'])

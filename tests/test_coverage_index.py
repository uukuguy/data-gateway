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
                self.assertEqual(entry['assessment']['sample_status'], 'unverified')
                self.assertFalse(entry['assessment']['scan_complete'])
                self.assertFalse(entry['result']['data']['scan_complete'])
                self.assertEqual(entry['result']['status'], 'partial')
                self.assertEqual([g['reason'] for g in entry['result']['gaps']], ['missing_annual_partition'])

    def test_pinned_pages_reject_changed_selection_after_reopen(self):
        from data_gateway.source_errors import SourceError
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'coverage.sqlite'
            index = CoverageIndex(path)
            metric = {'id':'a'}
            def write(start, revision='v1', selected=metric):
                index.put(revision, selected, start, start+'end', {'status':'ok','data':{'sources':[]}})
            for day in ('02','03','04'):
                write(day)
            page = index.list('v1',metric,limit=1)
            self.assertEqual(page['total_entries'],3)
            self.assertEqual(page['next_offset'],1)
            token = page['index_ref']
            write('01',revision='v2')
            write('01',selected={'id':'b'})
            last = CoverageIndex(path).list('v1',metric,offset=1,limit=2,expected_index_ref=token)
            self.assertEqual([e['start_time'] for e in last['entries']],['03','04'])
            self.assertIsNone(last['next_offset'])
            self.assertEqual(last['index_ref'],token)
            for revision,selected in [('v2',metric),('v1',None),('v1',{'id':'b'})]:
                with self.assertRaises(SourceError) as exc:
                    index.list(revision,selected,offset=1,expected_index_ref=token)
                self.assertEqual(exc.exception.reason,'coverage_index_changed')
            write('01')
            self.assertEqual(index.list('v1',metric,offset=1,limit=1)['entries'],page['entries'])
            with self.assertRaises(SourceError):
                index.list('v1',metric,offset=1,expected_index_ref=token)

    def test_refresh_same_window_and_eviction_invalidate_index_ref(self):
        import sqlite3
        from unittest.mock import patch
        from data_gateway.source_errors import SourceError
        with tempfile.TemporaryDirectory() as d, patch('grid_database.domain.coverage_index.time.time',return_value=1):
            index = CoverageIndex(Path(d)/'coverage.sqlite')
            for count in (1,2):
                index.put('v',{},'start','end',{'status':'ok','data':{'count':count}})
                if count == 2:
                    with self.assertRaises(SourceError):
                        index.list('v',expected_index_ref=previous)
                previous = index.list('v')['index_ref']
            with sqlite3.connect(index.path) as db:
                db.execute('DELETE FROM coverage')
            with self.assertRaises(SourceError):
                index.list('v',expected_index_ref=previous)
            self.assertNotEqual(index.list('v')['index_ref'],index.list('other')['index_ref'])

    def test_write_between_selection_and_page_cannot_change_page(self):
        from contextlib import closing
        from unittest.mock import patch
        from data_gateway.source_errors import SourceError
        with tempfile.TemporaryDirectory() as d:
            index = CoverageIndex(Path(d)/'coverage.sqlite')
            writer = CoverageIndex(index.path)
            with closing(index._connect()) as db:
                db.execute('PRAGMA journal_mode=WAL')
            observation = {'status':'ok','data':{'sources':[]}}
            writer.put('v',{},'02','03',observation)
            first = index.list('v')
            inserted = []
            def on_statement(sql):
                if sql.startswith('SELECT observed,payload'):
                    inserted.append(writer.put('v',{},'01','02',observation))
            reader = index._connect()
            reader.set_trace_callback(on_statement)
            with patch.object(index,'_connect',return_value=reader):
                page = index.list('v',expected_index_ref=first['index_ref'])
            self.assertEqual(inserted,[True])
            self.assertEqual(first, page)
            with self.assertRaises(SourceError):
                index.list('v',expected_index_ref=first['index_ref'])

    def test_stale_metric_is_not_a_verified_empty_index(self):
        from data_gateway.source_errors import SourceError
        with tempfile.TemporaryDirectory() as d:
            index = CoverageIndex(Path(d)/'coverage.sqlite')
            with self.assertRaises(SourceError) as exc:
                index.list('new',{'revision':'old'})
            self.assertEqual(exc.exception.reason,'metric_revision_changed')

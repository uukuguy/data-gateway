"""Time-series provider routing must preserve the existing data and cache contract."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from build_database_fixture import build
from data_gateway.service import Gateway


class ProviderSeriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'fixture';build(self.root,profile='small')
        config=json.loads((self.root/'gateway.json').read_text())
        config['limits']['cache_path']='cache/statistics.sqlite3'
        (self.root/'gateway.json').write_text(json.dumps(config))
        self.gateway=Gateway.from_file(self.root/'gateway.json')
        self.args=dict(mapping='synthetic.power',object_id='SYN000',measurement_id='P',
            start_time='2026-01-01T00:00:00+08:00',end_time='2026-01-02T00:00:00+08:00',source_id='synthetic.complete')

    def test_series_values_identity_and_metadata_are_preserved(self):
        response=self.gateway.query_database_series(**self.args)
        self.assertEqual(response['status'],'partial')  # Original fixture lacks confirmed metadata units.
        self.assertEqual(len(response['data']['points']),96)
        self.assertEqual([p['value'] for p in response['data']['points']],[float(n) for n in range(100,196)])
        self.assertEqual(response['provenance']['source_id'],'synthetic.complete')
        self.assertEqual(response['provenance']['source_object_id'],'SYN000')
        self.assertEqual(response['provenance']['provider']['kind'],'synthetic')
        self.assertIn('series.query',self.gateway.providers.describe()[0]['configured_operations'])

    def test_statistics_reuse_cache_and_keep_same_result(self):
        first=self.gateway.query_database_series(**self.args,statistics=['count','mean','max'])
        self.assertEqual(first['data'][0]['result']['data']['count'],96)
        with patch('data_gateway.database.series.read_series',side_effect=AssertionError('cached query must not reread source')):
            second=self.gateway.query_database_series(**self.args,statistics=['count','mean','max'])
        self.assertEqual(first['data'][0]['result']['data'],second['data'][0]['result']['data'])
        self.assertEqual(second['provenance']['provider']['provider_id'],'database.primary')

    def test_missing_and_ambiguous_data_are_not_configuration_failures(self):
        missing=self.gateway.query_database_series(**{**self.args,'source_id':'absent'})
        self.assertEqual(missing['status'],'unavailable')
        self.assertNotEqual(missing['gaps'][0]['reason'],'source_capability_not_configured')
        ambiguous=self.gateway.query_database_series(**{**self.args,'source_id':None})
        self.assertNotEqual(ambiguous['status'],'ok')
        self.assertIn('provider',ambiguous['provenance'])

    def test_statistics_outer_gap_copies_ambiguous_source(self):
        ambiguous=self.gateway.query_database_series(**{**self.args,'source_id':None}, statistics=['count'])
        self.assertEqual(ambiguous['status'],'error')
        self.assertEqual(ambiguous['gaps'][0]['reason'],'ambiguous_data_source')
        self.assertIn('select source_id explicitly', ambiguous['gaps'][0]['message'])
        self.assertEqual(ambiguous['gaps'][0]['scope']['query_index'], 0)
        self.assertEqual(ambiguous['data'][0]['result']['gaps'][0]['reason'],'ambiguous_data_source')
        self.assertNotEqual(ambiguous['gaps'][0]['reason'],'query_error')

    def test_same_gateway_entry_accepts_an_explicit_alternative_adapter(self):
        from data_gateway.providers import ProviderDescriptor
        from data_gateway.contracts import result
        calls=[]
        def query(**arguments):
            calls.append(arguments)
            return result('partial',{'points':[]},gaps=[{'reason':'fixture_gap','message':'test coverage gap'}])
        self.gateway.providers.register(ProviderDescriptor('fake-team','Fake team','synthetic','mcp'),{'series.query':query})
        self.gateway.series_provider_id='fake-team'
        with patch.object(self.gateway.database,'provenance',side_effect=AssertionError('no implicit database fallback')):
            response=self.gateway.query_database_series(**self.args)
        self.assertEqual(response['status'],'partial')
        self.assertEqual(calls[0]['object_id'],'SYN000')
        self.assertEqual(response['provenance']['provider']['provider_id'],'fake-team')

    def test_statistics_reuse_is_scoped_to_snapshot_and_separate_from_raw(self):
        def query(**options):
            return self.gateway.query_database_series(**self.args, **options)

        def statistics(names):
            return query(statistics=names)['data'][0]['result']

        backend = self.gateway.database
        backend.snapshot_id = 'version-one'
        raw = query()
        first = statistics(['count'])
        self.assertFalse(first['calculation']['cache_hit'])
        self.assertEqual(raw['data']['data_ref'], first['provenance']['data_ref'])
        with patch('data_gateway.database.series.read_series', side_effect=AssertionError('unexpected sample read')):
            second = statistics(['mean', 'max'])
        self.assertEqual(second['data']['mean'], 147.5)
        self.assertEqual(second['provenance']['source_query_ids'], [first['provenance']['request_id']])
        from data_gateway.database.series import read_series
        with patch('data_gateway.database.series.read_series', wraps=read_series) as read:
            self.assertEqual(query()['data'], raw['data'])
            self.assertTrue(read.called)
            read.reset_mock()
            bypass = query(statistics=['count'], cache_mode='bypass')['data'][0]['result']
            self.assertTrue(read.called)
            self.assertFalse(bypass['calculation']['cache_hit'])
        backend.snapshot_id = 'version-two'
        changed = statistics(['count'])
        self.assertFalse(changed['calculation']['cache_hit'])
        self.assertNotEqual(changed['provenance']['data_ref'], raw['data']['data_ref'])
        self.assertEqual(changed['provenance']['data_revision'], 'version-two')

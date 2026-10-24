import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.database.series import read_series
from data_gateway.contracts import DatabaseSeriesMapping
from data_gateway.measurement import SourceError
from data_gateway.service import Gateway


class DatabaseSeriesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.path=self.root/'data.sqlite'
        with sqlite3.connect(self.path)as c:
            for year in [2024,2025]:
                c.execute(f'CREATE TABLE H_{year}(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,V00 TEXT,V01 TEXT,V02 TEXT,PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME))')
            c.execute("INSERT INTO H_2024 VALUES ('001','P','A','2024-12-31 23:57:00','1','2','0')")
            c.execute("INSERT INTO H_2025 VALUES ('001','P','A','2025-01-01 00:00:00','3',NULL,'5')")
        self.backend=DatabaseBackend(SQLiteDriver(self.path),schemas=['main'])
        self.mapping=DatabaseSeriesMapping(id='power',table_pattern='main.H_{year}',value_columns=['V00','V01','V02'],sample_seconds=60,bucket_seconds=180)

    def test_wide_cross_year_boundary_zero_and_null(self):
        points=read_series(self.backend,self.mapping,'001','P','2024-12-31T23:59:00+08:00','2025-01-01T00:02:00+08:00','A')
        self.assertEqual([x['value']for x in points],[0,3,None]);self.assertFalse(points[-1]['valid'])
        self.assertEqual(points[0]['source_value'],'0')
        self.assertEqual(points[0]['time'],'2024-12-31T23:59:00+08:00')

    def test_source_ambiguity_is_not_silently_merged(self):
        with sqlite3.connect(self.path)as c:c.execute("INSERT INTO H_2025 VALUES ('001','P','B','2025-01-01 00:00:00','8','9','10')")
        with self.assertRaises(SourceError):read_series(self.backend,self.mapping,'001','P','2025-01-01T00:00:00+08:00','2025-01-01T00:01:00+08:00')

    def test_seconds_keep_native_grain(self):
        mapping=self.mapping.model_copy(update={'sample_seconds':1,'bucket_seconds':3})
        points=read_series(self.backend,mapping,'001','P','2025-01-01T00:00:00+08:00','2025-01-01T00:00:03+08:00','A')
        self.assertEqual(len(points),3);self.assertEqual(points[2]['time'],'2025-01-01T00:00:02+08:00')

    def test_configured_database_dataset_reuses_existing_statistics(self):
        cfg={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'database_series':[self.mapping.model_dump()],
             'limits':{'cache_path':None},'datasets':[{'id':'power','backend':'database','database_mapping':'power','object_id':'001','measurement_id':'P','source_id':'A','object_name':'测试电网','indicator':'有功','unit':'MW','semantics_confirmed':True}]}
        path=self.root/'gateway.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        response=g.get_operation_series('power','2025-01-01T00:00:00+08:00','2025-01-01T00:03:00+08:00')
        self.assertEqual(response['status'],'partial');self.assertEqual(response['provenance']['database_driver'],'sqlite')
        response=g.get_operation_statistics([{'data_ref':'power','start_time':'2025-01-01T00:00:00+08:00','end_time':'2025-01-01T00:03:00+08:00'}])['data'][0]['result']
        self.assertEqual(response['data']['mean'],4);self.assertEqual(response['data']['count'],2)

    def test_seconds_statistics_do_not_count_minutes(self):
        cfg={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'database_series':[self.mapping.model_copy(update={'sample_seconds':1,'bucket_seconds':3}).model_dump()],
             'limits':{'cache_path':None},'datasets':[{'id':'freq','backend':'database','database_mapping':'power','sample_seconds':1,'object_id':'001','measurement_id':'P','source_id':'A','object_name':'测试','indicator':'频率','unit':'Hz','semantics_confirmed':True}]}
        path=self.root/'g.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        response=g.get_operation_statistics([{'data_ref':'freq','start_time':'2025-01-01T00:00:00+08:00','end_time':'2025-01-01T00:00:03+08:00'}])['data'][0]['result']
        self.assertEqual(response['calculation']['expected_points'],3)
        self.assertEqual(response['calculation']['input_step_minutes'],1/60)

    def test_database_file_change_invalidates_monthly_input_cache(self):
        cfg={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'database_series':[self.mapping.model_dump()],
             'limits':{'cache_path':'stats.sqlite'},'datasets':[{'id':'power','backend':'database','database_mapping':'power','object_id':'001','measurement_id':'P','source_id':'A','object_name':'测试','indicator':'P','unit':'MW','semantics_confirmed':True}]}
        path=self.root/'g.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        q={'data_ref':'power','start_time':'2025-01-01T00:00:00+08:00','end_time':'2025-01-01T00:03:00+08:00'}
        self.assertEqual(g.get_operation_statistics([q])['data'][0]['result']['data']['max']['value'],5)
        with sqlite3.connect(self.path)as c:c.execute("UPDATE H_2025 SET V02='9'")
        response=g.get_operation_statistics([q])['data'][0]['result']
        self.assertEqual(response['data']['max']['value'],9)
        self.assertFalse(response['provenance']['served_from_cache'])

    def test_explicit_mapping_reads_without_prebound_data_ref(self):
        cfg={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'database_series':[self.mapping.model_dump()],'limits':{'cache_path':None}}
        path=self.root/'g.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        response=g.query_database_series('power','001','P','2025-01-01T00:00:00+08:00','2025-01-01T00:03:00+08:00',source_id='A')
        self.assertEqual([p['value']for p in response['data']['points']],[3,None,5])
        self.assertIsNone(response['provenance']['unit'])
        self.assertIn('database_series',g.discover_data_capabilities()['data'])

    def test_deadline_checked_before_next_page(self):
        from unittest.mock import patch
        page = {'rows': [], 'next_offset': 1, 'stable_ordering': True}
        catalog = self.backend._catalog()
        with patch.object(self.backend, '_catalog', return_value=catalog), \
             patch.object(self.backend, 'query_records', return_value=page) as query, \
             patch('data_gateway.database.series.time.monotonic', side_effect=[0, 0, 0, 2]):
            with self.assertRaises(SourceError):
                read_series(self.backend, self.mapping, '001', 'P',
                            '2025-01-01T00:00:00+08:00', '2025-01-01T00:03:00+08:00',
                            'A', timeout=1)
        self.assertEqual(query.call_count, 1)

    def test_discover_sources_counts_window_samples_and_nulls_without_merging(self):
        with sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO H_2025 VALUES ('001','P','B','2025-01-01 00:00:00','8','9','10')")
        response = read_series(self.backend, self.mapping, '001', 'P',
            '2025-01-01T00:01:00+08:00', '2025-01-01T00:03:00+08:00', discover_sources=True)
        sources = {s['source_id']: s for s in response['sources']}
        self.assertEqual(set(sources), {'A', 'B'})
        self.assertEqual(sources['A']['sample_records'], 2)
        self.assertEqual(sources['A']['non_null_records'], 1)
        self.assertEqual(sources['B']['non_null_records'], 2)
        self.assertFalse(response['coverage_complete'])
        self.assertTrue(response['scan_complete'])

    def test_discovery_budget_fails_instead_of_returning_incomplete_sources(self):
        with self.assertRaises(SourceError):
            read_series(self.backend, self.mapping, '001', 'P',
                '2025-01-01T00:00:00+08:00', '2025-01-01T00:03:00+08:00',
                discover_sources=True, max_points=2)

    def test_discovery_reports_missing_annual_table(self):
        response = read_series(self.backend, self.mapping, '001', 'P',
            '2026-01-01T00:00:00+08:00', '2026-01-01T00:01:00+08:00', discover_sources=True)
        self.assertEqual(response['sources'], [])
        self.assertEqual(response['missing_tables'], ['main.H_2026'])

    def test_source_discovery_reports_missing_null_and_valid_coverage(self):
        data = read_series(self.backend,self.mapping,'001','P','2025-01-01T00:00:00+08:00',
                           '2025-01-01T00:06:00+08:00',discover_sources=True)
        source = data['sources'][0]
        self.assertEqual(source['coverage']['expected_points'],6)
        self.assertEqual(source['coverage']['missing_points'],3)
        self.assertEqual(source['coverage']['null_points'],1)
        self.assertEqual(source['coverage']['valid_points'],2)
        self.assertEqual(source['coverage']['longest_invalid_run_points'],3)
        self.assertAlmostEqual(source['coverage']['valid_ratio'],2/6)

    def test_source_discovery_clips_expected_grid_to_non_aligned_window(self):
        data = read_series(self.backend,self.mapping,'001','P','2025-01-01T00:00:30+08:00',
                           '2025-01-01T00:02:30+08:00',discover_sources=True)
        self.assertEqual(data['sources'][0]['coverage']['expected_points'],2)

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

    def test_float64_extrema_and_threshold_preserve_raw_decimal_evidence(self):
        from decimal import Decimal
        from unittest.mock import patch
        from grid_database.domain.object_metrics import ObjectMetrics

        readings = ('1', '1.00000000000000001', '0.99999999999999999')
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE H_2025 SET V00=?, V01=?, V02=?", readings)
        config = self.root / 'g.json'
        config.write_text(json.dumps(dict(
            data_backend='database', database=dict(driver='sqlite', data_path=self.path.name,
                                                   schemas=['main'], source_id='fixture'),
            database_series=[self.mapping.model_dump()], limits=dict(cache_path='stats.sqlite'))))
        gateway = Gateway.from_file(config)
        ref = dict(mapping_id='power', object_ref=dict(object_id='001', object_type='grid'), measurement_id='P')
        start, end = '2025-01-01T00:00:00+08:00', '2025-01-01T00:03:00+08:00'
        exact = list(map(Decimal, readings))
        self.assertEqual((exact.index(max(exact)), exact.index(min(exact))), (1, 2))
        self.assertEqual(sum(v > 1 for v in exact), 1)
        with patch.object(ObjectMetrics, '_validate_ref', return_value=self.mapping):
            for tool, args in [(gateway.query_database_series, ('power', '001', 'P')),
                               (gateway.query_object_series, (ref,))]:
                raw = tool(*args, start, end, source_id='A')['data']['points']
                self.assertEqual(tuple(p['source_value'] for p in raw), readings)
                self.assertEqual([p['value'] for p in raw], [1.0] * 3)
                for mode, resolution in [('bypass', 'period'), ('refresh', 'hour'), ('use', 'day')]:
                    with self.subTest(tool=tool.__name__, mode=mode):
                        packet = tool(*args, start, end, source_id='A', cache_mode=mode,
                                      statistics=['min', 'max', 'above_count', 'above_days', 'count'],
                                      threshold=1.0, resolution=resolution)
                        result = packet['data'][0]['result']
                        expected = dict(min=dict(value=1.0, time=start), max=dict(value=1.0, time=start),
                                        above_count=0, above_days=0, count=3)
                        data = result['data']
                        if resolution == 'period':
                            self.assertEqual(data, expected)
                        else:
                            self.assertEqual(data['summary'], expected)
                            self.assertEqual(data['points'][0]['statistics'], expected)
                        self.assertEqual(result['calculation']['cache_hit'], mode == 'use')
                        self.assertEqual(result['calculation']['extrema_ties'], 'earliest occurrence')
                        self.assertIn('float64', result['provenance']['numeric_representation'])

    def test_cached_calendar_buckets_reconcile_cross_year_null_zero_and_absence(self):
        from copy import deepcopy
        from datetime import datetime, timedelta
        from scripts.capstone_bucket_evidence import ABSENT, STATISTICS, check_buckets

        cfg = {'data_backend': 'database', 'database': {'driver': 'sqlite', 'data_path': 'data.sqlite',
               'schemas': ['main'], 'source_id': 'fixture'}, 'database_series': [self.mapping.model_dump()],
               'limits': {'cache_path': 'stats.sqlite'}}
        path = self.root / 'g.json'
        path.write_text(json.dumps(cfg))
        gateway = Gateway.from_file(path)
        boundary = datetime.fromisoformat('2025-01-01T00:00:00+08:00')
        start = boundary - timedelta(minutes=2)
        end = boundary + timedelta(minutes=5)
        samples = [2, 0, 3, None, 5, ABSENT, ABSENT]

        def query(left, right, resolution):
            return gateway.query_database_series(
                'power', '001', 'P', left.isoformat(), right.isoformat(), source_id='A',
                statistics=STATISTICS, resolution=resolution, cache_mode='use')

        query(start - timedelta(minutes=1), end + timedelta(minutes=1), 'period')
        for resolution, edges in {
            'hour': [boundary - timedelta(hours=1), boundary, boundary + timedelta(hours=1)],
            'day': [boundary - timedelta(days=1), boundary, boundary + timedelta(days=1)],
            'month': [boundary.replace(year=2024, month=12), boundary, boundary.replace(month=2)],
        }.items():
            packet = query(start, end, resolution)

            def verify(reply):
                check_buckets(reply, 'A', start, samples, resolution, edges)

            verify(packet)
            for defect in ('counts', 'boundary', 'extremum', 'interval', 'summary', 'partial'):
                with self.subTest(resolution=resolution, defect=defect):
                    broken = deepcopy(packet)
                    result = broken['data'][0]['result']
                    first, second = result['data']['points']
                    if defect == 'counts':
                        second['calculation'].update(invalid_points=2, unobserved_points=1)
                    elif defect == 'boundary':
                        second['window_start'] = start.isoformat()
                    elif defect == 'extremum':
                        first['statistics']['min']['time'] = start.isoformat()
                    elif defect == 'interval':
                        result['calculation']['cache']['intervals'][1]['received_points'] += 1
                    elif defect == 'summary':
                        result['data']['summary']['mean'] = 0
                    else:
                        first['partial_bucket'] = False
                    with self.assertRaises(AssertionError):
                        verify(broken)

    def test_raw_and_cached_statistics_distinguish_missing_empty_and_all_null(self):
        cfg = {'data_backend':'database', 'database':{'driver':'sqlite','data_path':'data.sqlite',
               'schemas':['main'],'source_id':'fixture'}, 'database_series':[self.mapping.model_dump()],
               'limits':{'cache_path':'stats.sqlite'}}
        path = self.root/'g.json'
        path.write_text(json.dumps(cfg))
        gateway = Gateway.from_file(path)
        cases = [
            ('2026-01-01T00:00','2026-01-01T00:01','missing_annual_partition',0),
            ('2025-01-01T00:03','2025-01-01T00:04','no_records',0),
            ('2025-01-01T00:01','2025-01-01T00:02','no_valid_samples',1),
            ('2023-12-31T23:59','2024-01-01T00:01','missing_annual_partition',0),
        ]
        for left,right,reason,received in cases:
            # Refresh invalidates a whole month. Seed each subwindow before the hit check.
            gateway.query_database_series('power','001','P','2025-01-01T00:00:00+08:00',
                                          '2025-01-01T00:04:00+08:00',source_id='A',statistics=['count'])
            for mode in ('raw','use','refresh'):
                with self.subTest(reason=reason, mode=mode):
                    args = {} if mode=='raw' else dict(statistics=['count'], cache_mode=mode)
                    response = gateway.query_database_series('power','001','P',left+':00+08:00',
                                                             right+':00+08:00',source_id='A', **args)
                    self.assertEqual(response['status'],'unavailable')
                    self.assertEqual(response['gaps'][0]['reason'],reason)
                    inner = response if mode=='raw' else response['data'][0]['result']
                    self.assertIsNone(inner['data'])
                    self.assertEqual(inner['calculation']['received_points'],received)
                    self.assertEqual(inner['calculation']['valid_points'],0)
                    self.assertEqual(inner['calculation']['invalid_points'],received)
                    self.assertEqual(inner['calculation']['unobserved_points'],inner['calculation']['expected_points']-received)
                    if mode == 'use':
                        self.assertEqual(inner['calculation']['cache_hit'], reason!='missing_annual_partition')

    def test_off_grid_observations_do_not_cover_absent_positions(self):
        from grid_database.database.access import _DatabaseAccumulator
        from data_gateway.contracts import parse_time
        acc = _DatabaseAccumulator()
        for stamp, value in (('00:00:00', 0), ('00:00:30', 2), ('00:01:00', None)):
            acc.add(dict(time=f'2025-01-01T{stamp}+08:00', value=value, valid=value is not None), 1)
        quality = acc.quality(parse_time('2025-01-01T00:00:00+08:00'),
                              parse_time('2025-01-01T00:03:00+08:00'), 1)
        self.assertEqual(quality['off_grid_points'], 1)
        self.assertEqual(quality['invalid_points'], 1)
        self.assertEqual(quality['unobserved_points'], 1)
        self.assertEqual(quality['coverage'], 'partial')

    def test_partial_series_separates_observed_null_from_absent_time(self):
        cfg = {'data_backend':'database', 'database':{'driver':'sqlite','data_path':'data.sqlite',
               'schemas':['main'],'source_id':'fixture'}, 'database_series':[self.mapping.model_dump()],
               'limits':{'cache_path':'stats.sqlite'}}
        path = self.root/'g.json'
        path.write_text(json.dumps(cfg))
        gateway = Gateway.from_file(path)
        for mode in ('raw','refresh','use'):
            args = {} if mode=='raw' else dict(statistics=['count','mean'],cache_mode=mode)
            packet = gateway.query_database_series('power','001','P','2025-01-01T00:00:00+08:00',
                                                   '2025-01-01T00:06:00+08:00',source_id='A',**args)
            result = packet if mode=='raw' else packet['data'][0]['result']
            self.assertEqual(result['status'],'partial')
            quality = result['calculation']
            self.assertEqual([quality[k] for k in ('expected_points','received_points','valid_points',
                'invalid_points','unobserved_points','missing_points')],[6,3,2,1,3,4])
            if mode != 'raw':
                self.assertEqual(result['data'],{'count':2,'mean':4})
                self.assertEqual(quality['cache_hit'],mode=='use')

    def test_valid_year_end_sample_survives_missing_next_partition(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO H_2025 VALUES ('001','P','A','2025-12-31 23:57:00','3','2','0')")
        cfg = {'data_backend':'database', 'database':{'driver':'sqlite','data_path':'data.sqlite',
               'schemas':['main'],'source_id':'fixture'}, 'database_series':[self.mapping.model_dump()],
               'limits':{'cache_path':'stats.sqlite'}}
        path = self.root/'g.json'
        path.write_text(json.dumps(cfg))
        gateway = Gateway.from_file(path)
        for mode in ('raw','refresh','use'):
            args = {} if mode=='raw' else dict(statistics=['count'], cache_mode=mode)
            response = gateway.query_database_series('power','001','P','2025-12-31T23:59:00+08:00',
                                                     '2026-01-01T00:01:00+08:00',source_id='A', **args)
            self.assertEqual(response['status'],'partial')
            inner = response if mode=='raw' else response['data'][0]['result']
            self.assertEqual(inner['gaps'][0]['reason'],'missing_annual_partition')
            self.assertEqual(inner['gaps'][0]['scope']['missing_tables'],['main.H_2026'])
            self.assertEqual(inner['calculation']['valid_points'],1)
            if mode == 'raw':
                self.assertEqual([point['value'] for point in inner['data']['points']], [0])
            else:
                self.assertEqual(inner['data']['count'],1)

    def test_alignment_preserves_positions_of_null_only_source_and_sparse_hours(self):
        from unittest.mock import patch
        from grid_database.domain.object_metrics import ObjectMetrics

        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO H_2025 VALUES ('001','P','B','2025-01-01 00:03:00',NULL,NULL,NULL)")
        cfg = {'data_backend':'database', 'database':{'driver':'sqlite','data_path':'data.sqlite',
               'schemas':['main'],'source_id':'fixture'}, 'database_series':[self.mapping.model_dump()],
               'limits':{'cache_path':None}}
        path = self.root/'g.json'
        path.write_text(json.dumps(cfg))
        gateway = Gateway.from_file(path)
        ref = dict(mapping_id='power',object_ref={'object_id':'001','object_type':'grid'},measurement_id='P')
        start, end = '2025-01-01T00:00:00+08:00', '2025-01-01T00:06:00+08:00'
        queries = [dict(metric_ref=ref, source_id=key) for key in ('A','B','C')]
        with patch.object(ObjectMetrics, '_validate_ref', return_value=self.mapping):
            packet = gateway.align_object_metrics(queries, start, end, 180)
            raw = gateway.query_object_series(ref,start,end,source_id='B')
        self.assertIsNone(raw['data'])
        self.assertEqual(packet['status'],'partial')
        self.assertEqual(packet['data']['common_coverage']['complete_bin_indices'],[])
        a,b,c = packet['data']['series']
        self.assertEqual(a['bins'][0]['valid_points'],2)
        self.assertEqual(b['source_status'],'unavailable')
        self.assertEqual(b['gaps'][0]['reason'],'no_valid_samples')
        self.assertEqual(c['gaps'][0]['reason'],'no_records')
        self.assertEqual([(r['invalid_points'], r['missing_points']) for r in b['bins']],[(0,3),(3,0)])
        self.assertEqual([(r['invalid_points'], r['missing_points']) for r in c['bins']],[(0,3),(0,3)])
        self.assertTrue(all(r['mean'] is None and not r['complete'] for r in b['bins']+c['bins']))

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
             'limits':{'cache_path':None}}
        path=self.root/'gateway.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        response=g.query_database_series('power','001','P','2025-01-01T00:00:00+08:00','2025-01-01T00:03:00+08:00',source_id='A')
        self.assertEqual(response['status'],'partial');self.assertEqual(response['provenance']['database_driver'],'sqlite')
        response=g.query_database_series('power','001','P','2025-01-01T00:00:00+08:00','2025-01-01T00:03:00+08:00',source_id='A',statistics=['mean','count'])['data'][0]['result']
        self.assertEqual(response['data']['mean'],4);self.assertEqual(response['data']['count'],2)

    def test_seconds_statistics_do_not_count_minutes(self):
        cfg={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'database_series':[self.mapping.model_copy(update={'sample_seconds':1,'bucket_seconds':3}).model_dump()],
             'limits':{'cache_path':None}}
        path=self.root/'g.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        response=g.query_database_series('power','001','P','2025-01-01T00:00:00+08:00','2025-01-01T00:00:03+08:00',source_id='A',statistics=['count'])['data'][0]['result']
        self.assertEqual(response['calculation']['expected_points'],3)
        self.assertEqual(response['calculation']['input_step_minutes'],1/60)

    def test_database_file_change_invalidates_monthly_input_cache(self):
        cfg={'data_backend':'database','database':{'driver':'sqlite','data_path':'data.sqlite','schemas':['main'],'source_id':'fixture'},'database_series':[self.mapping.model_dump()],
             'limits':{'cache_path':'stats.sqlite'}}
        path=self.root/'g.json';path.write_text(json.dumps(cfg));g=Gateway.from_file(path)
        args=dict(mapping='power',object_id='001',measurement_id='P',start_time='2025-01-01T00:00:00+08:00',end_time='2025-01-01T00:03:00+08:00',source_id='A',statistics=['max'])
        self.assertEqual(g.query_database_series(**args)['data'][0]['result']['data']['max']['value'],5)
        with sqlite3.connect(self.path)as c:c.execute("UPDATE H_2025 SET V02='9'")
        response=g.query_database_series(**args)['data'][0]['result']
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
        self.assertFalse(response['scan_complete'])

    def test_ambiguous_annual_table_is_not_a_missing_partition(self):
        from unittest.mock import patch
        from grid_database.database.drivers import Table
        mapping = self.mapping.model_copy(update={'table_pattern': 'H_{year}'})
        tables = [Table(schema, 'H_2026', 'H_2026') for schema in ('a', 'b')]
        with patch.object(self.backend, '_catalog', return_value=tables), self.assertRaises(SourceError) as caught:
            read_series(self.backend, mapping, '001', 'P', '2026-01-01T00:00:00+08:00',
                        '2026-01-01T00:01:00+08:00', discover_sources=True)
        self.assertEqual(caught.exception.reason, 'source_table_ambiguous')

    def test_partition_stop_uses_local_half_open_years(self):
        from grid_database.database.source_access import DatabaseSourceAccess
        def check(start, end):
            return DatabaseSourceAccess(self.backend).response('metric_sources', read_series,
                backend=self.backend, mapping=self.mapping, object_id='001', measurement_id='P',
                start_time=start, end_time=end, discover_sources=True)
        missing = check('2025-12-31T16:00:00Z', '2026-12-31T16:00:00Z')
        scope = missing['gaps'][0]['scope']
        self.assertEqual(scope['missing_years'], [2026])
        self.assertEqual(scope['mapping_id'], 'power')
        self.assertTrue(scope['all_requested_partitions_missing'])
        empty = check('2025-12-31T15:59:00Z', '2025-12-31T16:00:00Z')
        self.assertEqual(empty['gaps'], [])
        self.assertEqual(empty['data']['sources'], [])

    def test_missing_partition_retains_other_sources_but_not_complete_scan(self):
        from grid_database.database.source_access import DatabaseSourceAccess
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO H_2024 VALUES ('001','P','A','2024-01-01 00:00:00','1','2','3')")
        response = DatabaseSourceAccess(self.backend).response('metric_sources', read_series,
            backend=self.backend, mapping=self.mapping, object_id='001', measurement_id='P',
            start_time='2023-12-31T23:59:00+08:00', end_time='2024-01-01T00:01:00+08:00',
            discover_sources=True)
        self.assertEqual(response['status'], 'partial')
        self.assertEqual(response['gaps'][0]['reason'], 'missing_annual_partition')
        self.assertFalse(response['data']['scan_complete'])
        self.assertEqual(response['data']['missing_tables'], ['main.H_2023'])
        self.assertFalse(response['gaps'][0]['scope']['all_requested_partitions_missing'])
        source, = response['data']['sources']
        self.assertEqual(source['coverage']['valid_points'], 1)
        self.assertEqual(source['coverage']['missing_points'], 1)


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


class SourceContinuityTests(unittest.TestCase):
    def test_no_silent_source_switch_across_chunks_or_cached_months(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with sqlite3.connect(root / 'source.sqlite') as db:
                for year, source, stamp in (
                    (2024, 'A', '2024-12-31 23:59:00'),
                    (2025, 'B', '2025-01-01 00:00:00'),
                ):
                    db.execute(f'CREATE TABLE H_{year}(ID TEXT, MEAS_TYPE TEXT, DATASOURCE_ID TEXT, CREATE_TIME TIMESTAMP, V REAL)')
                    db.execute(f'INSERT INTO H_{year} VALUES (?,?,?,?,?)', ('01','P',source,stamp,7))
            mapping = DatabaseSeriesMapping(id='power', table_pattern='main.H_{year}',
                                            value_column='V', sample_seconds=60, bucket_seconds=60)
            config = root / 'gateway.json'
            config.write_text(json.dumps(dict(
                data_backend='database',
                database=dict(driver='sqlite', data_path='source.sqlite', schemas=['main'], source_id='local'),
                database_series=[mapping.model_dump()],
                limits=dict(chunk_days=1, cache_path='cache.sqlite'),
            )))
            gateway = Gateway.from_file(config)
            begin = '2024-12-31T00:00:00+08:00'
            boundary = '2025-01-01T00:00:00+08:00'
            end = '2025-01-01T00:01:00+08:00'

            def query(left, right, **kwargs):
                return gateway.query_database_series('power', '01', 'P', left, right, **kwargs)

            for left, right in ((begin, boundary), (boundary, end)):
                result = query(left, right, statistics=['count'])['data'][0]['result']
                self.assertEqual(result['data']['count'], 1)
                cached = query(left, right, statistics=['count'])
                inner = cached['data'][0]['result']
                self.assertTrue(inner['calculation']['cache_hit'])
                for packet in (cached, inner):
                    self.assertEqual(packet['provenance']['source_selection'], 'single_observed')
                    self.assertEqual(packet['provenance']['source_id'], 'A' if left == begin else 'B')
            for options in ({}, {'statistics': ['count']}, {'statistics': ['count'], 'cache_mode': 'bypass'}):
                with self.subTest(options=options):
                    result = query(begin, end, **options)
                    if options:
                        result = result['data'][0]['result']
                    self.assertEqual(result['status'], 'error')
                    self.assertEqual(result['gaps'][0]['reason'], 'ambiguous_data_source')
                    self.assertFalse(result.get('data'))
            one = query(begin, boundary)
            self.assertEqual(one['provenance']['source_selection'], 'single_observed')
            self.assertEqual(one['provenance']['source_id'], 'A')
            explicit = query(begin, end, source_id='B')
            self.assertEqual(explicit['provenance']['source_selection'], 'explicit')
            self.assertEqual([p['source_id'] for p in explicit['data']['points']], ['B'])

            with sqlite3.connect(root / 'source.sqlite') as db:
                db.execute("UPDATE H_2025 SET DATASOURCE_ID='A'")
            same = query(begin, end, statistics=['count'])['data'][0]['result']
            self.assertEqual(same['data']['count'], 2)
            self.assertEqual(same['provenance']['source_id'], 'A')
            self.assertEqual(same['provenance']['source_selection'], 'single_observed')


def test_duplicate_minute_is_not_complete_even_after_month_cache_reuse(tmp_path):
    with sqlite3.connect(tmp_path / 'source.sqlite') as db:
        db.execute('CREATE TABLE H_2025(ID TEXT, MEAS_TYPE TEXT, DATASOURCE_ID TEXT, CREATE_TIME TIMESTAMP, V REAL)')
        db.executemany('INSERT INTO H_2025 VALUES (?,?,?,?,?)',
                       [('01', 'P', 'A', '2025-01-01 00:00:00', 7)] * 3)
    mapping = DatabaseSeriesMapping(id='power', table_pattern='main.H_{year}',
                                    value_column='V', sample_seconds=60, bucket_seconds=60)
    config = tmp_path / 'gateway.json'
    config.write_text(json.dumps(dict(
        data_backend='database',
        database=dict(driver='sqlite', data_path='source.sqlite', schemas=['main'], source_id='local'),
        database_series=[mapping.model_dump()], limits=dict(cache_path='cache.sqlite'),
    )))
    gateway = Gateway.from_file(config)
    for statistics, hit in ((None, False), (['count'], False), (['count'], True)):
        result = gateway.query_database_series(
            'power', '01', 'P', '2025-01-01T00:00:00+08:00', '2025-01-01T00:01:00+08:00',
            source_id='A', statistics=statistics)
        if statistics:
            result = result['data'][0]['result']
            assert result['calculation']['cache_hit'] is hit
            assert result['data']['count'] == 1
        else:
            assert len(result['data']['points']) == 1
        assert result['calculation']['coverage'] == 'partial'
        assert result['calculation']['duplicate_records'] == 2
        assert result['calculation']['missing_points'] == 0

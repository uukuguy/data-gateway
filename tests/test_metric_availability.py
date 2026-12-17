import sqlite3
import tempfile
import unittest
from pathlib import Path
from data_gateway.contracts import DatabaseSeriesMapping
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.database.availability import metric_availability


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);p=Path(t.name)/'data'
        with sqlite3.connect(p) as c:
            c.executescript('''
            CREATE TABLE H_2025(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,V TEXT);
            INSERT INTO H_2025 VALUES('x','P','A','2025-01-01 01:00:00',NULL),('x','P','A','2025-02-01 01:00:00','1'),('x','P','B','2025-03-01 01:00:00','2'),('other','P','A','2025-04-01 01:00:00','3');
            ''')
        self.b=DatabaseBackend(SQLiteDriver(p),schemas=['main'])
        self.m=DatabaseSeriesMapping(id='x',table_pattern='main.H_{year}',value_column='V')

    def test_actual_object_metric_extents_keep_sources_and_missing_year(self):
        data=metric_availability(self.b,self.m,'x','P',2024,2025)
        self.assertEqual(data['years'][0]['status'],'partition_missing')
        sources=data['years'][1]['sources']
        self.assertEqual([r['record_count'] for r in sources],[2,1])
        self.assertEqual(sources[0]['first_record_time'],'2025-01-01 01:00:00')
        self.assertFalse(data['continuous_coverage_verified'])
        self.assertFalse(data['non_null_samples_verified'])

    def test_source_selection_and_year_budget(self):
        data=metric_availability(self.b,self.m,'x','P',2025,2025,source_id='B')
        self.assertEqual(len(data['years'][0]['sources']),1)
        with self.assertRaises(ValueError):metric_availability(self.b,self.m,'x','P',2000,2025)

    def test_record_span_is_a_lower_bound_not_continuity(self):
        with sqlite3.connect(self.b.driver.data_path) as db:
            db.executemany("INSERT INTO H_2025 VALUES ('s','P','A',?,NULL)", [
                ('2025-01-01 00:00:00',), ('2025-01-01 00:00:00',),
                ('2025-01-01 00:03:00',)])
        data = metric_availability(self.b,self.m,'s','P',2025,2025)
        self.assertTrue(data['scan_complete'])
        source, = data['years'][0]['sources']
        self.assertEqual(source['record_span_slots'],4)
        self.assertEqual(source['minimum_missing_record_slots'],1)
        self.assertEqual(data['record_interval_seconds'],60)
        self.assertFalse(data['continuous_coverage_verified'])
        self.assertFalse(data['non_null_samples_verified'])

    def test_wide_buckets_use_record_interval_and_unaligned_endpoints_are_unknown(self):
        mapping = DatabaseSeriesMapping(id='wide',table_pattern='main.H_{year}',
            value_columns=['V','V2'],sample_seconds=1800,bucket_seconds=3600)
        with sqlite3.connect(self.b.driver.data_path) as db:
            db.execute('ALTER TABLE H_2025 ADD COLUMN V2 TEXT')
            db.executemany("INSERT INTO H_2025 VALUES ('s','P',?,?,NULL,NULL)", [
                ('A','2025-01-01 00:00:00'),('A','2025-01-01 02:00:00'),
                ('B','2025-01-01 00:01:00'),('C',None)])
        data = metric_availability(self.b,mapping,'s','P',2025,2025)
        self.assertEqual(data['record_interval_seconds'],3600)
        a,b,c = data['years'][0]['sources']
        self.assertEqual((a['record_span_slots'],a['minimum_missing_record_slots']),(3,1))
        self.assertEqual(a['calendar_year_bounds'], {
            'record_slots': 8760, 'leading_missing_slots': 0,
            'trailing_missing_slots': 8757, 'minimum_missing_slots': 8758,
        })
        for source in (b,c):
            self.assertIsNone(source['calendar_year_bounds'])
            self.assertIsNone(source['record_span_slots'])
            self.assertIsNone(source['minimum_missing_record_slots'])

    def test_missing_partition_is_partial_and_empty_connected_year_is_complete(self):
        from grid_database.database.source_access import DatabaseSourceAccess
        def read(year):
            return DatabaseSourceAccess(self.b).response('metric_availability',metric_availability,
                backend=self.b,mapping=self.m,object_id='empty',measurement_id='P',start_year=year,end_year=2025)
        missing = DatabaseSourceAccess(self.b).response('metric_availability',metric_availability,
            backend=self.b,mapping=self.m,object_id='empty',measurement_id='P',start_year=2026,end_year=2026)
        self.assertTrue(missing['gaps'][0]['scope']['all_requested_partitions_missing'])
        self.assertNotIn('next_tool', missing['data'])
        partial = read(2024)
        self.assertFalse(partial['gaps'][0]['scope']['all_requested_partitions_missing'])
        self.assertEqual(partial['status'],'partial')
        self.assertEqual(partial['gaps'][0]['reason'],'missing_annual_partition')
        self.assertEqual(partial['gaps'][0]['scope']['missing_tables'],['main.H_2024'])
        self.assertFalse(partial['data']['scan_complete'])
        empty = read(2025)
        self.assertTrue(empty['data']['scan_complete'])
        self.assertEqual(empty['status'],'ok')
        self.assertEqual(empty['data']['years'][0]['status'],'no_matching_records')

    def test_disconnected_and_missing_years_are_separate_gaps(self):
        from unittest.mock import patch
        from grid_database.database.drivers import Table
        from grid_database.database.source_access import DatabaseSourceAccess
        tables = [Table('main','H_2025','H_2025',available=False)]
        with patch.object(self.b,'_catalog',return_value=tables):
            result = DatabaseSourceAccess(self.b).response('metric_availability',metric_availability,
                backend=self.b,mapping=self.m,object_id='x',measurement_id='P',start_year=2024,end_year=2025)
        self.assertEqual(result['status'],'partial')
        self.assertEqual([g['reason'] for g in result['gaps']],
                         ['missing_annual_partition','annual_partition_not_connected'])
        self.assertEqual(result['data']['disconnected_tables'],['main.H_2025'])
        self.assertFalse(result['data']['scan_complete'])

    def test_aligned_equal_counts_do_not_certify_continuity(self):
        with sqlite3.connect(self.b.driver.data_path) as db:
            db.executemany("INSERT INTO H_2025 VALUES ('s','P','A',?,NULL)", [
                ('2025-01-01 00:00:00',), ('2025-01-01 00:00:00',),
                ('2025-01-01 00:02:00',)])
        data = metric_availability(self.b,self.m,'s','P',2025,2025)
        source, = data['years'][0]['sources']
        self.assertEqual(source['minimum_missing_record_slots'],0)
        self.assertFalse(data['continuous_coverage_verified'])
        self.assertFalse(data['non_null_samples_verified'])

    def test_calendar_bounds_use_local_year_and_preserve_duplicate_lower_bound(self):
        with sqlite3.connect(self.b.driver.data_path) as db:
            db.execute('CREATE TABLE H_2024 AS SELECT * FROM H_2025 WHERE 0')
            db.executemany("INSERT INTO H_2024 VALUES ('s','P',?,?,NULL)", [
                ('A','2023-12-31T16:01:00Z'), ('A','2023-12-31T16:01:00Z'),
                ('A','2023-12-31T16:03:00Z'), ('B','2025-01-01T00:00:00+08:00')])
        data = metric_availability(self.b,self.m,'s','P',2024,2024)
        a,b = data['years'][0]['sources']
        self.assertEqual(a['minimum_missing_record_slots'],0)
        self.assertEqual(a['calendar_year_bounds'], {
            'record_slots': 527040, 'leading_missing_slots': 1,
            'trailing_missing_slots': 527036, 'minimum_missing_slots': 527037,
        })
        self.assertIsNone(b['calendar_year_bounds'])
        self.assertEqual(b['record_span_slots'],1)

    def test_last_slot_of_year_is_included_and_no_slots_are_invented(self):
        with sqlite3.connect(self.b.driver.data_path) as db:
            db.execute("INSERT INTO H_2025 VALUES ('s','P','A','2025-12-31 23:59:00',NULL)")
        data = metric_availability(self.b,self.m,'s','P',2025,2025)
        source, = data['years'][0]['sources']
        self.assertEqual(source['calendar_year_bounds'], {
            'record_slots': 525600, 'leading_missing_slots': 525599,
            'trailing_missing_slots': 0, 'minimum_missing_slots': 525599,
        })
        self.assertEqual(source['minimum_missing_record_slots'],0)
        self.assertFalse(data['non_null_samples_verified'])

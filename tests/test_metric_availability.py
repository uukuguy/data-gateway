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

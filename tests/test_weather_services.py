import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.weather_services import WeatherServices, align_observations


class WeatherServiceTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);p=Path(tmp.name)/'db'
        with sqlite3.connect(p) as c:
            c.executescript('''
            CREATE TABLE SG_COM_WEATHERSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,NEAR_STATION TEXT,LATITUDE TEXT,LONGITUDE TEXT);
            INSERT INTO SG_COM_WEATHERSTATION_B VALUES('w','气象站','s','0','100'),('u','未关联站',NULL,'10','101');
            CREATE TABLE SG_CON_COMMONSUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,CONNECTIVE_PG_ID TEXT);
            INSERT INTO SG_CON_COMMONSUBSTATION_B VALUES('s','厂站','g');
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('g','电网');
            ''')
        self.service=WeatherServices(DatabaseBackend(SQLiteDriver(p),source_id='test',schemas=['main']),'main')

    def test_declared_association_preserves_unlinked_stations_and_zero_coordinate(self):
        data=self.service.find(limit=10)
        by={r['object']['object_ref']['object_id']:r for r in data['stations']}
        self.assertEqual(by['w']['coordinates']['latitude_source_value'],'0')
        self.assertEqual(by['w']['grid']['object_ref']['object_id'],'g')
        self.assertIsNone(by['u']['station'])
        self.assertFalse(data['station_observations_verified'])

    def test_scope_filter_and_paging_reference(self):
        with patch('data_gateway.region_members.RegionMembers.query',return_value={
            'scope_ref':'r','next_offset':None,'members':[{'object_ref':{'object_id':'g'}}]}):
            data=self.service.find(scope='华北')
            self.assertEqual(len(data['stations']),1)
            with self.assertRaises(ValueError):self.service.find(scope='华北',expected_query_ref='old')

    def test_exact_time_alignment_never_fills_or_interpolates(self):
        weather=[{'time':'2025-01-01 00:00:00','metrics':{}},{'time':'2025-01-01 00:01:00','metrics':{}}]
        points=[{'time':'2025-01-01T00:00:00+08:00','value':0,'valid':True},
                {'time':'2025-01-01T00:00:30+08:00','value':9,'valid':True}]
        data=align_observations(weather,points)
        self.assertEqual(data['rows'][0]['measurement']['value'],0)
        self.assertIsNone(data['rows'][1]['measurement'])
        self.assertEqual(data['unmatched_weather_instants'],1)
        self.assertEqual(data['measurement_points_not_on_weather_axis'],1)

    def test_duplicate_observations_are_ambiguous_not_last_wins(self):
        w={'time':'2025-01-01 00:00:00','metrics':{}}
        data=align_observations([w,w],[{'time':'2025-01-01T00:00:00+08:00','value':1,'valid':True}])
        self.assertEqual(data['rows'][0]['status'],'ambiguous')
        self.assertEqual(len(data['rows'][0]['weather_records']),2)

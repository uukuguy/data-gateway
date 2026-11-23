import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.observations import Observations
from data_gateway.transfer_plans import TransferPlans
from data_gateway.measurement import SourceError


class ObservationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'db'
        with sqlite3.connect(path) as c:
            c.executescript('''
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('g','测试'),('h','邻网');
            CREATE TABLE SG_CON_PWRGRID_H_WEATHERLIVE_2025(ID TEXT,DATASOURCE_ID TEXT,DATE_TIME TIMESTAMP,TEMPERATURE TEXT,HUMIDITY TEXT,RAIN TEXT,PRIMARY KEY(ID,DATASOURCE_ID,DATE_TIME));
            INSERT INTO SG_CON_PWRGRID_H_WEATHERLIVE_2025 VALUES
             ('g','a','2025-12-31 23:59:00','0',NULL,NULL),('g','b','2025-12-31 23:59:00','2','73','73'),
             ('g','a','2025-12-31 10:00:00','10',NULL,'1'),('g','a','2025-12-31 11:00:00','20',NULL,NULL),
             ('g','b','2025-12-31 10:00:00','abc',NULL,'3'),('h','a','2025-12-31 10:00:00','5',NULL,'2');
            CREATE TABLE SG_DEV_DBREAKER_H_SCHANGE_2026(ID TEXT, DATASOURCE_ID TEXT,OCCUR_TIME TIMESTAMP,FEEDER_ID TEXT,STATUS_VALUE TEXT,PRIMARY KEY(ID,DATASOURCE_ID,OCCUR_TIME));
            INSERT INTO SG_DEV_DBREAKER_H_SCHANGE_2026 VALUES('d','a','2026-01-01 00:00:00','f','1002');
            CREATE TABLE SG_CON_CPSMCORRIDOR_B(CORRIDROR_ID TEXT PRIMARY KEY,CORRIDROR_NAME TEXT);
            INSERT INTO SG_CON_CPSMCORRIDOR_B VALUES('r','通道');
            CREATE TABLE SG_CON_CPSMCORRIDOR_F_CORRIDORIDM_2024(CORRIDROR_ID TEXT, PDATE DATE,DATASOURCE_ID TEXT,DATA_TYPE TEXT,CASE_ID TEXT,UPDATE_TIME TEXT,V0015 TEXT,V2400 TEXT,PRIMARY KEY(CORRIDROR_ID,PDATE,DATASOURCE_ID,DATA_TYPE,CASE_ID));
            INSERT INTO SG_CON_CPSMCORRIDOR_F_CORRIDORIDM_2024 VALUES('r','2024-08-05','s','type','c1','2025-01-24','0','2'),('r','2024-08-05','s','type','c2','2025-01-24','1','3');
            ''')
        backend = DatabaseBackend(SQLiteDriver(path),source_id='test',schemas=['main'])
        self.observations = Observations(backend,'main'); self.plans = TransferPlans(backend,'main')
        self.ref = {'source_instance':'test','object_type':'grid','object_id':'g'}

    def test_weather_zero_null_sources_and_missing_year_preserved(self):
        result = self.observations.weather(self.ref,'2025-12-31T23:59:00+08:00','2026-01-01T00:01:00+08:00')
        self.assertEqual(len(result['observations']),2)
        self.assertEqual(result['observations'][0]['metrics']['temperature']['source_value'],'0')
        self.assertIsNone(result['observations'][0]['metrics']['humidity']['source_value'])
        self.assertEqual(len(result['missing_tables']),1)
        with self.assertRaises(SourceError) as exceeded:
            self.observations.weather(self.ref,'2025-12-31T23:59:00+08:00','2026-01-01T00:01:00+08:00',max_records=1)
        self.assertEqual(exceeded.exception.reason, 'source_response_limit')
        self.assertIn('max_records=1', str(exceeded.exception))
        self.assertIn('1000', str(exceeded.exception))
        with self.assertRaises(ValueError):
            self.observations.weather({**self.ref,'source_instance':'other'},'x','y')

    def test_daily_weather_uses_grid_ids_and_keeps_missing_values(self):
        other = {**self.ref, 'object_id': 'h'}
        result = self.observations.summarize_days([self.ref, other], '2025-12-31T00:00:00+08:00', '2026-01-01T00:00:00+08:00')
        days = {(row['object_id'], row['source_id']): row for row in result['days']}
        first = days[('g', 'a')]
        self.assertEqual(first['date'], '2025-12-31')
        self.assertEqual(first['temperature']['max'], 20)
        self.assertEqual(first['temperature']['average'], 10)
        self.assertEqual(first['rainfall']['sum'], 1)
        self.assertEqual(first['rainfall']['missing_count'], 2)
        self.assertEqual(days[('g', 'b')]['temperature']['max'], 2)
        self.assertEqual(days[('g', 'b')]['temperature']['missing_count'], 1)
        self.assertEqual(days[('g', 'b')]['rainfall']['sum'], 76)
        self.assertEqual(days[('h', 'a')]['temperature']['average'], 5)
        self.assertNotIn('prefix', result)
        self.assertIn('ID prefixes are not regions', result['association'])
        missing = self.observations.summarize_days([{**self.ref, 'object_id': 'missing'}], '2025-12-31T00:00:00+08:00', '2026-01-01T00:00:00+08:00')
        self.assertEqual(missing['days'], [])
        self.assertEqual(missing['gaps'][0]['reason'], 'object_not_found')
        with self.assertRaises(ValueError):
            self.observations.summarize_days([{**self.ref, 'object_type': 'plant'}], '2025-12-31T00:00:00+08:00', '2026-01-01T00:00:00+08:00')

    def test_weather_rejects_a_non_grid_target_before_reading_the_directory(self):
        from grid_database.domain.observations import BusinessObjects
        with patch.object(BusinessObjects, 'get') as read:
            with self.assertRaisesRegex(ValueError, 'require a grid object_ref'):
                self.observations.weather({**self.ref, 'object_type': 'city'}, 'x', 'y')
            read.assert_not_called()

    def test_events_half_open_window_and_no_state_reconstruction(self):
        result = self.observations.events('breaker_change','2026-01-01T00:00:00+08:00','2026-01-01T00:01:00+08:00',feeder_id='f')
        self.assertEqual(result['events'][0]['state_or_signal_code'],'1002')
        self.assertFalse(result['state_reconstructed'])
        result = self.observations.events('breaker_change','2025-12-31T23:59:00+08:00','2026-01-01T00:00:00+08:00')
        self.assertEqual(result['events'],[])
        with self.assertRaises(ValueError):
            self.observations.events('breaker_change','2026-01-01T00:00:00+08:00','2026-03-01T00:00:00+08:00')

    def test_plans_keep_variants_and_do_not_relabel_update_as_issue_time(self):
        ref = self.plans.find('corridor')['routes'][0]['route_ref']
        result = self.plans.query(ref,'2024-08-05','intraday')
        self.assertEqual(len(result['plans']),2)
        self.assertEqual(result['plans'][0]['updated_at'],'2025-01-24')
        self.assertEqual(result['plans'][0]['slots'][-1]['source_slot'],'V2400')
        self.assertFalse(result['selected_latest'])
        self.assertIsNone(result['plans'][0]['unit'])
        self.assertEqual(len(self.plans.query(ref,'2024-08-05','intraday',case_id='c2')['plans']),1)
        with self.assertRaises(SourceError): self.plans.query(ref,'2024-08-05','intraday',max_records=1)
        with self.assertRaises(ValueError): self.plans.query({**ref,'source_instance':'other'},'2024-08-05')
        with self.assertRaises(ValueError): self.plans.query(ref,'2024-08-05',case_id='c1')

    def test_plan_semantics_resolve_with_matching_object_and_measurement(self):
        from unittest.mock import patch
        from data_gateway.source_semantics import SourceSemantics
        ref = self.plans.find('corridor')['routes'][0]['route_ref']
        with patch.object(SourceSemantics, 'metric', return_value={'status':'resolved','name':'买入电量','unit':'MWh'}):
            result = self.plans.query(ref,'2024-08-05','intraday')
        self.assertEqual(result['plans'][0]['unit'], 'MWh')
        self.assertEqual(result['plans'][0]['metric_definition']['name'], '买入电量')

    def test_corridor_path_members_are_returned_without_electrical_claim(self):
        from unittest.mock import patch
        backend = self.plans.backend
        original = backend.query_records
        def query(table, **kwargs):
            if table.endswith('SG_CON_CPSMPATH_B'):
                return {'rows':[{'PATH_ID':'path','PATH_NAME':'路径','CORRIDROR_ID':'r'}], 'next_offset':None,'stable_ordering':True}
            if table.endswith('SG_CON_CPSMPATH_B_GROUP'):
                return {'rows':[{'PATH_ID':'path','TLINE_ID':'missing','TLINE_NO':'1','TLINE_DIRECTION':1001}], 'next_offset':None,'stable_ordering':True}
            if table.endswith('SG_CON_CPSMTLINE_B'):
                return {'rows':[], 'next_offset':None,'stable_ordering':True}
            return original(table,**kwargs)
        ref = self.plans.find('corridor')['routes'][0]['route_ref']
        with patch.object(backend,'query_records',side_effect=query):
            data = self.plans.paths(ref)
        self.assertEqual(data['paths'][0]['members'][0]['identity_status'],'unresolved_or_ambiguous')
        self.assertFalse(data['electrical_path_verified'])
        self.assertEqual(data['paths'][0]['members'][0]['sequence_source_value'],'1')

    def test_outage_overlap_includes_prior_start_and_marks_unknown_end(self):
        # The existing fixture's driver path is a local temporary SQLite database.
        from unittest.mock import patch
        original = self.observations.backend.query_records
        calls=[]
        def query(table, **kwargs):
            if 'H_OUTAGE' in table:
                calls.append(kwargs['filters'])
                return {'rows':[{'ID':'d','DATASOURCE_ID':'s','POWER_OFF_ST':'2025-12-31 23:00:00',
                                 'POWER_OFF_ET':None if kwargs['filters'].get('POWER_OFF_ET') is None else '2026-01-01 01:00:00'}],
                        'next_offset':None,'stable_ordering':True}
            return original(table,**kwargs)
        from types import SimpleNamespace
        with patch.object(self.observations.backend,'_catalog',return_value=[SimpleNamespace(key='main.SG_DEV_DPWRTRANSFM_H_OUTAGE_2025',name='SG_DEV_DPWRTRANSFM_H_OUTAGE_2025')]), patch.object(self.observations.backend,'query_records',side_effect=query):
            data=self.observations.events('transformer_outage','2026-01-01T00:00:00+08:00','2026-01-01T00:30:00+08:00',time_selection='overlap')
        self.assertEqual(len(data['events']),2)
        self.assertEqual(data['events'][1]['overlap_status'],'end_unknown_candidate')
        self.assertEqual(calls[0]['POWER_OFF_ST']['op'],'lt')
        self.assertEqual(calls[0]['POWER_OFF_ET']['op'],'gt')
        with self.assertRaises(ValueError):
            self.observations.events('breaker_signal','2026-01-01T00:00:00+08:00','2026-01-01T00:30:00+08:00',time_selection='overlap')

    def test_route_placeholder_name_is_flagged_without_destroying_identity(self):
        with sqlite3.connect(self.plans.backend.driver.data_path) as c:
            c.execute("UPDATE SG_CON_CPSMCORRIDOR_B SET CORRIDROR_NAME='null'")
        route=self.plans.find('corridor')['routes'][0]
        self.assertEqual(route['route_ref']['route_id'],'r')
        self.assertEqual(route['name_quality'],'missing_or_placeholder')

    def test_event_catalog_state_is_separate_from_historical_event_code(self):
        with sqlite3.connect(self.observations.backend.driver.data_path) as c:
            c.executescript('''
            CREATE TABLE SG_DEV_DBREAKER_B(ID TEXT PRIMARY KEY,NAME TEXT,FEEDER_ID TEXT,RUNNING_STATE INTEGER);
            INSERT INTO SG_DEV_DBREAKER_B VALUES('d','目录设备','f',1003);
            CREATE TABLE SG_CON_FEEDERLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,GRID_ID TEXT);
            INSERT INTO SG_CON_FEEDERLINE_B VALUES('f','馈线','g');
            ''')
        data=self.observations.events('breaker_change','2026-01-01T00:00:00+08:00','2026-01-01T00:01:00+08:00')
        item=data['events'][0]
        self.assertEqual(item['catalog_context']['device']['object_ref']['object_id'],'d')
        self.assertEqual(item['state_or_signal_code'],'1002')
        self.assertEqual(item['catalog_context']['declared_running_state']['code'],1003)
        self.assertFalse(item['catalog_context']['historical_state_verified'])

    def test_missing_event_catalog_identity_is_an_explicit_gap(self):
        data=self.observations.events('breaker_change','2026-01-01T00:00:00+08:00','2026-01-01T00:01:00+08:00')
        self.assertIn('event_catalog_identity_unresolved',[g['reason'] for g in data['gaps']])
        self.assertEqual(data['events'][0]['catalog_context']['device_status'],'source_unavailable')

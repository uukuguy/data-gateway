import sqlite3
import tempfile
import unittest
from pathlib import Path
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.resource_services import ResourceServices


class ResourceServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'db'
        with sqlite3.connect(path) as conn:
            conn.executescript('''
                CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY, NAME TEXT, CONNECTIVE_PG_ID TEXT);
                INSERT INTO SG_CON_PLANT_B VALUES('p','混合电站','g');
                CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT);
                INSERT INTO SG_CON_PWRGRID_B VALUES('g','测试电网');
                CREATE TABLE SG_CON_PLANT_B_EESS(ID TEXT PRIMARY KEY, RATED_POWER TEXT,RATED_ENERGY TEXT);
                INSERT INTO SG_CON_PLANT_B_EESS VALUES('p','100.0000','200.0000'),('orphan','1','2');
                CREATE TABLE SG_CON_PLANT_B_PV(ID TEXT PRIMARY KEY, CAPACITY TEXT,ENERGY_STORAGE_CAPACITY TEXT);
                INSERT INTO SG_CON_PLANT_B_PV VALUES('p','100','1');
                CREATE TABLE SG_CON_SECTION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT,MEMBER_COUNT INTEGER,FORMULA_STR TEXT);
                INSERT INTO SG_CON_SECTION_B VALUES('s','测试断面','g',3,'A+B');
            ''')
        self.service = ResourceServices(DatabaseBackend(SQLiteDriver(path), source_id='test', schemas=['main']), 'main')
        self.ref = {'source_instance': 'test', 'object_type': 'plant', 'object_id': 'p'}

    def test_subtypes_preserved_and_ratings_not_summed(self):
        data = self.service.get(self.ref)
        profiles = {p['resource_type']: p for p in data['profiles']}
        self.assertEqual(set(profiles), {'storage', 'solar'})
        energy = profiles['storage']['parameters'][1]
        self.assertEqual((energy['source_value'],energy['unit']), ('200.0000','MWh'))
        self.assertIsNone(profiles['solar']['parameters'][0]['unit'])
        self.assertFalse(data['operating_capability_verified'])
        self.assertEqual(data['relations'][0]['status'], 'resolved')

    def test_inventory_keeps_orphan_and_paginates(self):
        first = self.service.list('storage', limit=1)
        self.assertEqual(first['resources'][0]['identity_status'], 'unresolved_or_ambiguous')
        second = self.service.list('storage', limit=1, offset=first['next_offset'])
        self.assertEqual(second['resources'][0]['object']['object_ref'], self.ref)
        with self.assertRaises(ValueError): self.service.list('unknown')
        with self.assertRaises(ValueError): self.service.get({**self.ref, 'source_instance': 'other'})

    def test_section_formula_is_evidence_not_executed_membership(self):
        data = self.service.section({**self.ref, 'object_type': 'section', 'object_id': 's'})
        self.assertEqual(data['definition']['declared_member_count']['source_value'], 3)
        self.assertEqual(data['definition']['formula']['source_value'], 'A+B')
        self.assertIsNone(data['members'])
        self.assertFalse(data['formula_executed'])

    def test_region_resource_query_filters_before_paging(self):
        from unittest.mock import patch
        members = {'scope_ref': 'scope-v1', 'total_members': 1, 'next_offset': None,
                   'members': [{'object_ref': {'object_id': 'g'}}]}
        with patch('data_gateway.region_members.RegionMembers.query', return_value=members):
            page = self.service.list('storage', scope='华北', limit=1)
            self.assertEqual(page['resources'][0]['object']['object_ref'], self.ref)
            self.assertEqual(page['total_resources'], 1)
            self.assertIsNone(page['next_offset'])
            self.assertTrue(page['scope_ref'].startswith('resource-scope:'))
            with self.assertRaises(ValueError):
                self.service.list('storage', scope='华北', expected_scope_ref='old')

    def test_resource_type_discovery_reports_source_availability(self):
        types = {r['resource_type']: r for r in self.service.discover()['resource_types']}
        self.assertIn('nuclear', types)
        self.assertTrue(types['storage']['available'])
        self.assertFalse(types['nuclear']['available'])
        self.assertFalse(self.service.discover()['types_mutually_exclusive'])

    def test_primary_type_summary_counts_each_plant_once_not_each_subtype(self):
        with sqlite3.connect(self.service.backend.driver.data_path) as c:
            c.executescript("ALTER TABLE SG_CON_PLANT_B ADD COLUMN PLANT_TYPE INTEGER; UPDATE SG_CON_PLANT_B SET PLANT_TYPE=1001; INSERT INTO SG_CON_PLANT_B VALUES('q','未知类型','g',NULL),('z','外部','other',1001);")
        from unittest.mock import patch
        with patch('data_gateway.region_members.RegionMembers.query',return_value={
            'scope_ref':'x','members':[{'object_ref':{'object_id':'g'}}],'next_offset':None}):
            result=self.service.summary('华北')
        self.assertEqual(result['total_plants'],2)
        self.assertEqual(sum(g['plant_count'] for g in result['groups']),2)
        self.assertTrue(result['groups_mutually_exclusive'])
        self.assertFalse(result['operating_capacity_verified'])

    def test_primary_group_members_match_counts_and_reject_changed_inventory(self):
        from unittest.mock import patch
        from data_gateway.measurement import SourceError
        with sqlite3.connect(self.service.backend.driver.data_path) as c:
            c.executescript("ALTER TABLE SG_CON_PLANT_B ADD COLUMN PLANT_TYPE INTEGER; UPDATE SG_CON_PLANT_B SET PLANT_TYPE=1001; INSERT INTO SG_CON_PLANT_B VALUES('q','第二个','g',1001);")
        with patch('data_gateway.region_members.RegionMembers.query', return_value={
            'scope_ref':'x','members':[{'object_ref':{'object_id':'g'}}],'next_offset':None}):
            summary = self.service.summary('华北')
            group = summary['groups'][0]
            args = dict(member_group_ref=group['group_ref'], expected_summary_ref=summary['summary_ref'], limit=1)
            first = self.service.summary('华北', **args)
            second = self.service.summary('华北', offset=first['next_offset'], **args)
            self.assertEqual(first['total_members'], group['plant_count'])
            self.assertNotEqual(first['members'][0]['object_ref'], second['members'][0]['object_ref'])
            self.assertIsNone(second['next_offset'])
            with sqlite3.connect(self.service.backend.driver.data_path) as c:
                c.execute("UPDATE SG_CON_PLANT_B SET PLANT_TYPE=1002 WHERE ID='q'")
            with self.assertRaises(SourceError):
                self.service.summary('华北', **args)

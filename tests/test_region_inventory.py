import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.region_inventory import RegionInventory
from data_gateway.source_errors import SourceError


class RegionInventoryTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);p=Path(t.name)/'db'
        with sqlite3.connect(p) as c:
            c.executescript('''
            CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY,NAME TEXT,PG_ID TEXT);
            INSERT INTO SG_CON_SUBSTATION_B VALUES('s','站','g'),('collision','歧义站','g'),('outside','外站','other');
            CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY,NAME TEXT,CONNECTIVE_PG_ID TEXT);
            INSERT INTO SG_CON_PLANT_B VALUES('p','厂','g'),('collision','歧义厂','other');
            CREATE TABLE SG_DEV_GENERATOR_B(ID TEXT PRIMARY KEY,NAME TEXT,ST_ID TEXT);
            INSERT INTO SG_DEV_GENERATOR_B VALUES('a','机组','p'),('b','歧义机组','collision'),('c','外部机组','outside');
            CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,START_ST_ID TEXT,END_ST_ID TEXT);
            INSERT INTO SG_DEV_ACLINE_B VALUES('l','边界线','s','outside'),('bad','歧义线','s','collision');
            ''')
        self.service=RegionInventory(DatabaseBackend(SQLiteDriver(p),source_id='test',schemas=['main']),'main')
        mock=patch('data_gateway.region_members.RegionMembers.query',return_value={
            'scope_ref':'scope1','next_offset':None,'members':[{'object_ref':{'object_id':'g'}}]})
        mock.start();self.addCleanup(mock.stop)

    def test_station_ownership_is_unambiguous_and_paged_in_database(self):
        data=self.service.list('华北','generator',limit=1)
        self.assertEqual(data['total_objects'],1)
        self.assertEqual(data['objects'][0]['object_ref']['object_id'],'a')
        self.assertEqual(data['ambiguous_station_ids_excluded'],1)

    def test_inventory_revision_cannot_mix_regions_or_object_types(self):
        page = self.service.list('华北', 'generator', limit=1)
        for stale in ('old', page['region_scope_ref'], self.service.list('华北','line')['scope_ref']):
            with self.assertRaises(SourceError) as failure:
                self.service.list('华北', 'generator', offset=1, expected_scope_ref=stale)
            self.assertEqual(failure.exception.reason, 'inventory_scope_changed')
        same = self.service.list('华北', 'generator', offset=1, expected_scope_ref=page['scope_ref'])
        self.assertEqual(same['objects'], [])

    def test_cross_boundary_line_included_but_ambiguous_endpoint_excluded(self):
        data=self.service.list('华北','line')
        self.assertEqual([x['object_ref']['object_id'] for x in data['objects']],['l'])
        self.assertEqual(data['membership_rule'],'any_endpoint_station_in_scope')
        self.assertFalse(data['electrical_model_complete'])

    def test_null_station_ids_cannot_poison_membership_exclusion(self):
        with sqlite3.connect(self.service.backend.driver.data_path) as c:
            c.execute("INSERT INTO SG_CON_SUBSTATION_B VALUES(NULL,'缺标识一','g')")
            c.execute("INSERT INTO SG_CON_SUBSTATION_B VALUES(NULL,'缺标识二','g')")
        data=self.service.list('华北','generator')
        self.assertEqual(data['total_objects'],1)
        self.assertEqual(data['objects'][0]['object_ref']['object_id'],'a')

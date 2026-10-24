import sqlite3
import tempfile
import unittest
from pathlib import Path
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.region_members import RegionMembers
from data_gateway.measurement import SourceError

class RegionMembersTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'regions.sqlite'
        with sqlite3.connect(self.path) as c:
            c.execute('CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT,PARENT_ID TEXT)')
            c.executemany('INSERT INTO SG_CON_PWRGRID_B VALUES(?,?,?)',[
                ('0101990000','全国电网',None),('0101990100','国家电网','0101990000'),
                ('0101990200','南方电网','0101990000'),('0101990101','华北电网','0101990100'),
                ('0101990102','华东电网','0101990100'),('0101990103','华中电网','0101990100'),
                ('X','区域甲','0101990101'),('Y','区域乙','X')])
        backend=DatabaseBackend(SQLiteDriver(self.path),source_id='fixture',schemas=['main'],max_rows=2)
        self.service=RegionMembers(backend,schema='main')

    def test_all_grid_excludes_national_root_and_south_grid(self):
        page=self.service.query('全网',limit=2)
        ids=[]
        while True:
            ids += [m['object_ref']['object_id'] for m in page['members']]
            if page['next_offset'] is None:break
            page=self.service.query('全网',limit=2,offset=page['next_offset'],expected_scope_ref=page['scope_ref'])
        self.assertNotIn('0101990000',ids);self.assertNotIn('0101990200',ids)
        self.assertIn('Y',ids);self.assertEqual(len(ids),len(set(ids)))

    def test_combined_members_are_unique_and_explicit(self):
        data=self.service.query('三华',limit=2)
        self.assertEqual(data['total_members'],5)
        self.assertFalse(data['operating_status_verified'])
        self.assertFalse(data['historical_membership_verified'])

    def test_missing_root_does_not_publish_partial_as_complete(self):
        with self.assertRaises(SourceError):self.service.query('北三区')

    def test_cycle_is_rejected(self):
        with sqlite3.connect(self.path) as c:c.execute("UPDATE SG_CON_PWRGRID_B SET PARENT_ID='Y' WHERE ID='0101990101'")
        with self.assertRaises(SourceError):self.service.query('华北')

    def test_changed_members_reject_previous_reference(self):
        page=self.service.query('华北',limit=1)
        with sqlite3.connect(self.path) as c:c.execute("INSERT INTO SG_CON_PWRGRID_B VALUES('Z','新区域','X')")
        with self.assertRaises(SourceError):self.service.query('华北',limit=1,offset=1,expected_scope_ref=page['scope_ref'])

    def test_source_root_name_must_match_approved_binding(self):
        with sqlite3.connect(self.path) as c:c.execute("UPDATE SG_CON_PWRGRID_B SET NAME='另一个区域' WHERE ID='0101990101'")
        with self.assertRaises(SourceError):self.service.query('华北')

    def test_explicit_grid_reference_expands_subtree_under_state_grid(self):
        ref={'source_instance':'fixture','object_type':'grid','object_id':'X'}
        page=self.service.query(ref)
        self.assertEqual([m['object_ref']['object_id'] for m in page['members']],['X','Y'])
        self.assertEqual(page['root_grid_ids'],['X'])
        with self.assertRaises(ValueError):self.service.query({**ref,'source_instance':'other'})
        with self.assertRaises(SourceError):self.service.query({**ref,'object_id':'0101990200'})

    def test_explicit_root_must_not_bypass_parent_cycle(self):
        with sqlite3.connect(self.path) as c:c.execute("UPDATE SG_CON_PWRGRID_B SET PARENT_ID='Y' WHERE ID='X'")
        with self.assertRaises(SourceError):
            self.service.query({'source_instance':'fixture','object_type':'grid','object_id':'X'})

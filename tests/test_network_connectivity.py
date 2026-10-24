import sqlite3
import tempfile
import unittest
from pathlib import Path
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network import NetworkConnectivity
from data_gateway.measurement import SourceError

class NetworkTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/'db.sqlite'
        with sqlite3.connect(path) as c:
            c.executescript('''
            CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT PRIMARY KEY, NAME TEXT);
            INSERT INTO SG_CON_SUBSTATION_B VALUES('S1','甲站'),('S2','乙站');
            CREATE TABLE SG_CON_PLANT_B(ID TEXT PRIMARY KEY, NAME TEXT);
            CREATE TABLE SG_DEV_ACLINE_B(ID TEXT PRIMARY KEY,NAME TEXT,START_ST_ID TEXT,END_ST_ID TEXT);
            INSERT INTO SG_DEV_ACLINE_B VALUES('L1','甲乙线','S1','S2');
            CREATE TABLE SG_DEV_ACLINEEND_B(ID TEXT PRIMARY KEY,NAME TEXT,LINE_ID TEXT,ST_ID TEXT);
            INSERT INTO SG_DEV_ACLINEEND_B VALUES('E1','甲端','L1','S1'),('E2','乙端','L1','S2');
            CREATE TABLE SG_CON_PWRGRID_R_TOPO(ID TEXT PRIMARY KEY,FIRST_NODE_ID TEXT,SECOND_NODE_ID TEXT);
            INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES('E1','N1',NULL),('E2','N2','0000');
            CREATE TABLE SG_CON_PWRGRID_P_NODE(ID TEXT PRIMARY KEY,TYPE TEXT);
            INSERT INTO SG_CON_PWRGRID_P_NODE VALUES('N1','连接点'),('N2','连接点');
            ''')
        self.path=path
        self.backend=DatabaseBackend(SQLiteDriver(path),source_id='fixture',schemas=['main'])
        self.service=NetworkConnectivity(self.backend,schema='main')
        self.ref={'source_instance':'fixture','object_type':'substation','object_id':'S1'}

    def test_external_station_and_source_nodes_preserved(self):
        data=self.service.query([self.ref])
        self.assertEqual(len(data['lines']),1)
        self.assertEqual({n['id'] for n in data['nodes']},{'N1','N2'})
        self.assertEqual(data['boundary_station_ids'],['S2'])
        self.assertFalse(data['quality']['regional_model_complete'])
        self.assertFalse(data['quality']['electrical_bus_reduction_performed'])
        self.assertEqual(len(data['lines'][0]['terminals']),2)

    def test_missing_node_is_explicit_gap(self):
        with sqlite3.connect(self.path) as c:c.execute("DELETE FROM SG_CON_PWRGRID_P_NODE WHERE ID='N2'")
        data=self.service.query([self.ref])
        self.assertIn('connection_node_missing',[g['reason'] for g in data['gaps']])

    def test_historical_time_is_not_silently_ignored(self):
        with self.assertRaises(SourceError):self.service.query([self.ref],at_time='2025-01-01T00:00:00+08:00')

    def test_limits_fail_instead_of_silently_truncating(self):
        with sqlite3.connect(self.path) as c:c.execute("INSERT INTO SG_DEV_ACLINE_B VALUES('L2','第二线','S1','S2')")
        with self.assertRaises(SourceError):self.service.query([self.ref],max_lines=1)

    def test_cross_source_rejected(self):
        with self.assertRaises(ValueError):self.service.query([{**self.ref,'source_instance':'other'}])

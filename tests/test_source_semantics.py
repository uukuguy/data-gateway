import sqlite3
import tempfile
import unittest
from pathlib import Path
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.source_semantics import SourceSemantics


class SourceSemanticsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.path=Path(tmp.name)/'db'
        with sqlite3.connect(self.path) as c:
            c.executescript('''
            CREATE TABLE SG_META_OBJECT(CODE TEXT PRIMARY KEY,NAME_ENG TEXT,EFFECT_FLAG TEXT);
            INSERT INTO SG_META_OBJECT VALUES('0430','CPSMCORRIDOR','Y');
            CREATE TABLE SG_SYS_MEAS_B(OBJ_ID TEXT,MEAS_ID TEXT,MEAS_TYPE INTEGER,NAME_CHN TEXT,DESCR TEXT,PRIMARY KEY(OBJ_ID,MEAS_ID));
            INSERT INTO SG_SYS_MEAS_B VALUES('0430','53142132',2132,'买入电量','电量');
            CREATE TABLE SG_DIC_MEASTYPE(CODE INTEGER PRIMARY KEY,DIMENSION TEXT,EFFECT_FLAG TEXT);
            INSERT INTO SG_DIC_MEASTYPE VALUES(2132,'MWh','Y');
            CREATE TABLE SG_META_PROPERTY_DIC(TABLE_NAME TEXT,PROPERTY_NAME TEXT,DIC_TABLE_NAME TEXT,DIC_CODE TEXT,DIC_NAME TEXT,PRIMARY KEY(TABLE_NAME,PROPERTY_NAME));
            INSERT INTO SG_META_PROPERTY_DIC VALUES('GROUPS','DIR','SG_DIC_DIRECTION','CODE','NAME');
            CREATE TABLE SG_DIC_DIRECTION(CODE INTEGER PRIMARY KEY,NAME TEXT,EFFECT_FLAG TEXT);
            INSERT INTO SG_DIC_DIRECTION VALUES(1001,'正向','Y'),(1002,'旧反向','N');
            ''')
        self.service=SourceSemantics(DatabaseBackend(SQLiteDriver(self.path),schemas=['main']),'main')

    def test_metric_unit_requires_exact_object_and_active_definition(self):
        self.assertEqual(self.service.metric('0430','CPSMCORRIDOR','53142132')['unit'],'MWh')
        self.assertIsNone(self.service.metric('0430','WRONG','53142132')['unit'])
        with sqlite3.connect(self.path) as c:c.execute("UPDATE SG_SYS_MEAS_B SET NAME_CHN='作废'")
        self.assertIsNone(self.service.metric('0430','CPSMCORRIDOR','53142132')['unit'])

    def test_direction_requires_explicit_binding_and_active_code(self):
        self.assertEqual(self.service.dictionary('GROUPS','DIR',1001)['name'],'正向')
        self.assertIsNone(self.service.dictionary('OTHER','DIR',1001)['name'])
        self.assertIsNone(self.service.dictionary('GROUPS','DIR',1002)['name'])

import sqlite3
import tempfile
import unittest
from pathlib import Path
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.semantic_catalog import SemanticCatalog

class SemanticCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        path=Path(self.tmp.name)/'db.sqlite'
        with sqlite3.connect(path) as c:
            c.executescript('''CREATE TABLE GRID (ID TEXT PRIMARY KEY, STATE TEXT);
            CREATE TABLE SG_META_TABLE (TABLE_NAME_ENG TEXT,TABLE_NAME_CHN TEXT,OBJECT_CODE TEXT,EFFECT_FLAG TEXT,NOTES TEXT);
            INSERT INTO SG_META_TABLE VALUES ('GRID','电网目录','0101','Y','目录非历史');
            CREATE TABLE SG_META_PROPERTY (TABLE_NAME_ENG TEXT,PROPERTY_NAME_ENG TEXT,PROPERTY_NAME_CHN TEXT,EFFECT_FLAG TEXT,NOTES TEXT);
            INSERT INTO SG_META_PROPERTY VALUES ('GRID','STATE','运行状态','Y','目录时点');
            CREATE TABLE SG_META_PROPERTY_DIC (TABLE_NAME TEXT,PROPERTY_NAME TEXT,DIC_TABLE_NAME TEXT,DIC_CODE TEXT,DIC_NAME TEXT);
            INSERT INTO SG_META_PROPERTY_DIC VALUES ('GRID','STATE','DICT','CODE','NAME');
            CREATE TABLE DICT (CODE TEXT,NAME TEXT);
            CREATE TABLE SG_META_OBJECT (CODE TEXT, NAME_CHN TEXT,EFFECT_FLAG TEXT);
            INSERT INTO SG_META_OBJECT VALUES ('0101','电网','Y');''')
        self.b=DatabaseBackend(SQLiteDriver(path),schemas=['main']);self.s=SemanticCatalog(self.b)
    def test_search_business_label(self):
        p=self.s.search(query='电网目录')
        self.assertEqual(p['tables'][0]['table_ref'],'main.GRID')
        self.assertEqual(p['tables'][0]['semantic_status'],'declared')
    def test_exact_field_binding_and_unknown(self):
        d=self.s.describe('GRID'); fields={x['name']:x for x in d['columns']}
        self.assertEqual(fields['STATE']['business_definitions'][0]['PROPERTY_NAME_CHN'],'运行状态')
        self.assertEqual(fields['STATE']['declared_links'][0]['target_table'],'main.DICT')
        self.assertEqual(fields['ID']['semantic_status'],'unresolved')
        self.assertFalse(d['business_semantics_verified'])
    def test_duplicate_definition_not_selected(self):
        with sqlite3.connect(self.b.driver.data_path) as c:
            c.execute("INSERT INTO SG_META_TABLE VALUES ('GRID','其它','9999','Y',NULL)")
        self.assertEqual(self.s.describe('GRID')['semantic_status'],'ambiguous')

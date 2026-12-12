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

    def test_field_search_and_metadata_only_declaration_remain_discoverable(self):
        with sqlite3.connect(self.b.driver.data_path) as c:
            c.executescript("""INSERT INTO SG_META_TABLE VALUES ('PARAMS','线路电气参数','1200','Y','尚未导入');
            INSERT INTO SG_META_PROPERTY VALUES ('PARAMS','X','短路阻抗','Y','单位：欧姆');""")
        page=self.s.search(query='短路阻抗')
        self.assertEqual(page['total'],1)
        entry=page['tables'][0]
        self.assertEqual(entry['table_ref'],'main.PARAMS')
        self.assertFalse(entry['readable'])
        self.assertEqual(entry['data_availability'],'declared_only')
        self.assertEqual(entry['matched_columns'][0]['name'],'X')
        description=self.s.describe('main.PARAMS')
        self.assertFalse(description['physical_schema_verified'])
        self.assertEqual(description['columns'][0]['name'],'X')
        self.assertNotIn('execute_data_query',[x['tool'] for x in description['next_actions']])

    def test_connected_index_prefixes_are_explicit(self):
        with sqlite3.connect(self.b.driver.data_path) as connection:
            connection.execute('CREATE INDEX idx_grid_state ON GRID(STATE, ID)')
        described = self.s.describe('GRID')['index_use']
        match = next(item for item in described['connected_indexes'] if item['columns'] == ['STATE', 'ID'])
        self.assertEqual(match['usable_leading_prefixes'], [['STATE'], ['STATE', 'ID']])
        self.assertIn('CAST', described['seek_rule'])
        self.assertIn('高级数据探索', described['agent_action'])

    def test_description_gives_actionable_next_calls_and_search_filters_readability(self):
        d=self.s.describe('GRID')
        self.assertIn('next_actions',d)
        action=next(a for a in d['next_actions'] if a['tool']=='profile_data_table')
        self.assertEqual(action['arguments']['table'],'main.GRID')
        p=self.s.search(query='电网',readable_only=True)
        self.assertTrue(all(t['readable'] for t in p['tables']))

    def test_property_only_declaration_can_be_described_after_search(self):
        with sqlite3.connect(self.b.driver.data_path) as c:
            c.execute("INSERT INTO SG_META_PROPERTY VALUES ('ORPHAN','X','孤立字段定义','Y','')")
        entry=self.s.search('孤立字段定义')['tables'][0]
        description=self.s.describe(entry['table_ref'])
        self.assertEqual(description['columns'][0]['name'],'X')
        self.assertEqual(description['semantic_status'],'unresolved')

    def test_incomplete_catalog_does_not_imply_unique_or_missing_definitions(self):
        with sqlite3.connect(self.b.driver.data_path) as db:
            db.execute("INSERT INTO SG_META_TABLE VALUES ('GRID','Other','0101','Y',NULL)")
            db.execute("INSERT INTO SG_META_OBJECT VALUES ('0101','Other','Y')")
        self.b.max_rows = 1
        page = self.s.search('GRID', limit=1)
        self.assertFalse(page['metadata_search_complete'])
        self.assertFalse(page['total_is_exact'])
        self.assertEqual(page['tables'][0]['semantic_status'], 'unresolved')
        description = self.s.describe('GRID')
        self.assertFalse(description['metadata_complete'])
        self.assertEqual(description['metadata_gaps'], {
            'main.SG_META_TABLE': 'unstable_ordering', 'main.SG_META_OBJECT': 'unstable_ordering'})
        self.assertEqual(next(c for c in description['columns'] if c['name'] == 'STATE')['semantic_status'], 'declared')

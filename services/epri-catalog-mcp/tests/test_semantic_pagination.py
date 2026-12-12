"""Catalog completeness must follow the evidence available to the agent."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from epri_catalog.database.backend import DatabaseBackend
from epri_catalog.database.drivers import SQLiteDriver
from epri_catalog.semantic_catalog import SemanticCatalog


class SemanticPaginationTests(unittest.TestCase):
    def catalog(self, extra='', key=''):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'catalog.sqlite'
        with sqlite3.connect(path) as db:
            db.executescript(f"""
                CREATE TABLE SAMPLE (VALUE TEXT);
                CREATE TABLE SG_META_TABLE (ID INTEGER {key}, TABLE_NAME_ENG TEXT,
                    OBJECT_CODE TEXT, EFFECT_FLAG TEXT);
                INSERT INTO SG_META_TABLE VALUES (1,'SAMPLE','A','Y');
                {extra}
            """)
        return SemanticCatalog(DatabaseBackend(SQLiteDriver(path), schemas=['main'],
                                               allowed_tables=['main.*'], max_rows=1))

    def test_unstable_scan_stops_before_second_page(self):
        catalog = self.catalog("INSERT INTO SG_META_TABLE VALUES (2,'SAMPLE','B','Y');")
        with patch.object(catalog.backend, 'query_records', wraps=catalog.backend.query_records) as read:
            page = catalog.search('SAMPLE', limit=1)
            self.assertEqual(read.call_count, 1)
        self.assertFalse(page['total_is_exact'])
        self.assertFalse(page['metadata_search_complete'])
        self.assertEqual(page['metadata_gaps'], {'main.SG_META_TABLE': 'unstable_ordering'})
        for item in (page['tables'][0], catalog.describe('SAMPLE')):
            self.assertFalse(item['definitions_complete'])
            self.assertEqual(item['semantic_status'], 'unresolved')
            self.assertEqual(len(item['business_definitions']), 1)

    def test_stable_scan_retains_conflicting_definitions(self):
        catalog = self.catalog("INSERT INTO SG_META_TABLE VALUES (2,'SAMPLE','B','Y');", 'PRIMARY KEY')
        page = catalog.search('SAMPLE', limit=1)
        self.assertTrue(page['total_is_exact'])
        self.assertEqual(page['tables'][0]['semantic_status'], 'ambiguous')

    def test_object_gap_does_not_invalidate_single_page_table_definition(self):
        catalog = self.catalog("""
            CREATE TABLE SG_META_OBJECT (CODE TEXT, NAME_CHN TEXT);
            INSERT INTO SG_META_OBJECT VALUES ('A','one'), ('A','two');
        """)
        item = catalog.describe('SAMPLE')
        self.assertEqual(item['semantic_status'], 'declared')
        self.assertFalse(item['metadata_complete'])
        self.assertEqual(item['metadata_gaps'], {'main.SG_META_OBJECT': 'unstable_ordering'})

    def test_partial_field_matches_are_not_exact(self):
        catalog = self.catalog("""
            CREATE TABLE SG_META_PROPERTY (TABLE_NAME_ENG TEXT, PROPERTY_NAME_ENG TEXT, EFFECT_FLAG TEXT);
            INSERT INTO SG_META_PROPERTY VALUES ('SAMPLE','VALUE','Y'), ('SAMPLE','VALUE','Y');
        """)
        page = catalog.search('VALUE', limit=1)
        self.assertFalse(page['tables'][0]['matched_column_count_is_exact'])
        field = catalog.describe('SAMPLE')['columns'][0]
        self.assertFalse(field['definitions_complete'])
        self.assertEqual(field['semantic_status'], 'unresolved')

    def test_scan_limit_bounds_last_page_and_keeps_known_conflicts(self):
        catalog = self.catalog(key='PRIMARY KEY')
        catalog.backend.max_rows = 750
        with sqlite3.connect(catalog.backend.driver.data_path) as db:
            db.executemany("INSERT INTO SG_META_TABLE VALUES (?,'SAMPLE','A','Y')",
                           ((i,) for i in range(2, 20002)))
        page = catalog.search('SAMPLE', limit=1)
        self.assertEqual(page['metadata_gaps'], {'main.SG_META_TABLE': 'scan_limit'})
        self.assertEqual(len(page['tables'][0]['business_definitions']), 20000)
        self.assertEqual(page['tables'][0]['semantic_status'], 'ambiguous')

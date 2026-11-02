import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver


class DatabaseBackendTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.path=Path(self.directory.name)/'data.sqlite'
        with sqlite3.connect(self.path)as c:
            c.execute('CREATE TABLE OBJECTS (ID TEXT PRIMARY KEY, NAME TEXT, VALUE TEXT, NOTE TEXT)')
            c.executemany('INSERT INTO OBJECTS VALUES (?,?,?,?)',[('001','北京电网','1234567890123456.123456789',None),('002','河北电网','0',''),('003','北京_100%','2',"x' OR 1=1 --")])
        self.backend=DatabaseBackend(SQLiteDriver(self.path),source_id='test-copy',schemas=['main'])

    def test_discover_describe_and_paginate(self):
        page=self.backend.list_tables(limit=1)
        self.assertEqual(page['total'],1)
        self.assertEqual(page['tables'][0]['table'],'OBJECTS')
        info=self.backend.describe_table('main.OBJECTS')
        self.assertEqual(info['primary_key'],['ID'])
        self.assertEqual([c['name']for c in info['columns']],['ID','NAME','VALUE','NOTE'])
        result=self.backend.query_records('OBJECTS',limit=1)
        self.assertEqual(result['rows'][0]['ID'],'001');self.assertEqual(result['next_offset'],1)
        self.assertIsNone(result['total'])
        result=self.backend.query_records('OBJECTS',limit=1,offset=2)
        self.assertEqual(result['rows'][0]['ID'],'003');self.assertIsNone(result['next_offset'])

    def test_exact_codes_decimal_text_null_and_empty(self):
        result=self.backend.query_records('OBJECTS',filters={'ID':'001'})
        self.assertEqual(result['rows'][0]['VALUE'],'1234567890123456.123456789')
        self.assertIsNone(result['rows'][0]['NOTE'])
        self.assertEqual(self.backend.query_records('OBJECTS',filters={'NOTE':''})['rows'][0]['ID'],'002')
        self.assertEqual(self.backend.query_records('OBJECTS',filters={'NOTE':None})['rows'][0]['ID'],'001')

    def test_parameter_binding_and_literal_substring(self):
        self.assertEqual(self.backend.query_records('OBJECTS',filters={'NOTE':"x' OR 1=1 --"})['rows'][0]['ID'],'003')
        self.assertEqual(self.backend.query_records('OBJECTS',query='_100%')['rows'][0]['ID'],'003')
        self.assertEqual(self.backend.query_records('OBJECTS',filters={'ID':"' OR 1=1 --"})['rows'],[])
        with self.assertRaises(ValueError):self.backend.query_records('OBJECTS; DROP TABLE OBJECTS')
        with self.assertRaises(ValueError):self.backend.query_records('OBJECTS',columns=['ID; DROP'])
        with self.assertRaises(ValueError):self.backend.query_records('OBJECTS',filters={'unknown':'x'})

    def test_limits_schema_and_read_only(self):
        with self.assertRaises(ValueError):self.backend.query_records('OBJECTS',limit=1001)
        with self.assertRaises(ValueError):self.backend.query_records('OBJECTS',offset=-1)
        with self.assertRaises(ValueError):self.backend.query_records('other.OBJECTS')
        with self.backend.driver.session()as session:
            with self.assertRaises(Exception):session.read('DELETE FROM OBJECTS',[],10)
        self.assertEqual(len(self.backend.query_records('OBJECTS')['rows']),3)

    def test_range_filter_and_projection(self):
        result=self.backend.query_records('OBJECTS',columns=['ID'],filters={'ID':{'op':'gte','value':'002'}},order_by=['ID'])
        self.assertEqual(result['rows'],[{'ID':'002'},{'ID':'003'}])
        with self.assertRaises(ValueError):self.backend.query_records('OBJECTS',filters={'ID':{'op':'execute','value':'x'}})

    def test_missing_database_does_not_create_empty_file(self):
        missing=self.path.parent/'missing.sqlite'
        with self.assertRaises(Exception):DatabaseBackend(SQLiteDriver(missing),schemas=['main']).list_tables()
        self.assertFalse(missing.exists())

    def test_left_closed_time_range_handles_equivalent_timestamp_formats(self):
        with sqlite3.connect(self.path)as c:
            c.execute('CREATE TABLE TIMES (ID TEXT PRIMARY KEY, TS TIMESTAMP)')
            c.executemany('INSERT INTO TIMES VALUES (?,?)',[('1','2025-01-01 00:00:00'),('2','2025-01-01 00:00:00.000001'),('3','2025-01-01 00:00:01.0')])
        self.backend.list_tables(refresh=True)
        result=self.backend.query_records('TIMES',filters={'TS':{'op':'range','value':['2025-01-01 00:00:00.000000','2025-01-01 00:00:01']}})
        self.assertEqual([r['ID']for r in result['rows']],['1','2'])

    def test_describe_distinguishes_actual_connected_indexes(self):
        with sqlite3.connect(self.path) as c:
            c.execute('CREATE INDEX idx_name ON OBJECTS(NAME,ID)')
        indexes=self.backend.describe_table('OBJECTS')['connected_indexes']
        self.assertTrue(any(i['columns']==['NAME','ID'] for i in indexes))

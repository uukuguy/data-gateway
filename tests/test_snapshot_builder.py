import csv
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from data_gateway.snapshot_builder import build_snapshot
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver


class SnapshotBuilderTests(unittest.TestCase):
    def fixture(self, root):
        root.mkdir();items=[]
        for table,group in [('MEAS','full_metadata'),('OBJECTS','full_model')]:
            d=root/'data'/('GRID.'+table);d.mkdir(parents=True)
            columns=[{'name':'ID','type_name':'VARCHAR','precision':30,'scale':0},{'name':'VALUE','type_name':'DECIMAL','precision':30,'scale':9},{'name':'NOTE','type_name':'VARCHAR'}]
            schema={'schema':'GRID','table':table,'columns':columns,'primary_and_unique_keys':[{'CONSTRAINT_TYPE':'P','COLUMN_NAME':'ID','POSITION':'1'}]}
            (d/'schema.json').write_text(json.dumps(schema))
            chunk=d/'part-00000.jsonl.gz'
            with gzip.open(chunk,'wt')as f:f.write('["001","1234567890123456.123456789",null]\n["002","0",""]\n')
            info={'schema':'GRID','table':table,'rows':2,'limit':0,'chunks':[{'file':chunk.name,'rows':2,'bytes':chunk.stat().st_size,'sha256':hashlib.sha256(chunk.read_bytes()).hexdigest()}]}
            (d/'table.json').write_text(json.dumps(info))
            items.append({'schema':'GRID','table':table,'decision':group})
        with(root/'export-scope.csv').open('w')as f:
            w=csv.DictWriter(f,fieldnames=['schema','table','decision']);w.writeheader();w.writerows(items)
        return root

    def test_build_split_and_read_exact_fields(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            report=build_snapshot(export,out)
            self.assertTrue(report['complete']);self.assertTrue((out/'manifest.json').exists())
            db=DatabaseBackend(SQLiteDriver(out/'data.sqlite',out/'metadata.sqlite'),schemas=['GRID'])
            self.assertEqual(db.query_records('MEAS')['rows'][0],{'ID':'001','VALUE':'1234567890123456.123456789','NOTE':None})
            self.assertEqual(db.query_records('OBJECTS')['rows'][1]['NOTE'],'')
            self.assertEqual(db.describe_table('OBJECTS')['primary_key'],['ID'])
            self.assertEqual(len(db.list_tables()['tables']),2)

    def test_rebuild_resumes_without_duplicate_rows(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            build_snapshot(export,out);report=build_snapshot(export,out)
            self.assertEqual(report['rows'],4)
            db=DatabaseBackend(SQLiteDriver(out/'data.sqlite',out/'metadata.sqlite'),schemas=['GRID'])
            self.assertEqual(len(db.query_records('OBJECTS')['rows']),2)

    def test_metadata_only_lists_data_as_unavailable(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            build_snapshot(export,out,groups={'full_metadata'})
            db=DatabaseBackend(SQLiteDriver(metadata_path=out/'metadata.sqlite'),schemas=['GRID'])
            self.assertEqual(db.query_records('MEAS')['rows'][0]['ID'],'001')
            self.assertFalse(db.describe_table('OBJECTS')['readable'])

    def test_hash_mismatch_never_publishes_complete_manifest(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            p=export/'data/GRID.OBJECTS/part-00000.jsonl.gz';p.write_bytes(p.read_bytes()[:-2])
            with self.assertRaises(ValueError):build_snapshot(export,out)
            self.assertFalse((out/'manifest.json').exists())

    def test_new_export_identity_cannot_mix_with_previous_snapshot(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot';build_snapshot(export,out)
            p=export/'data/GRID.MEAS/table.json';d=json.loads(p.read_text());d['rows']=3;p.write_text(json.dumps(d))
            with self.assertRaises(ValueError):build_snapshot(export,out)

    def test_numeric_comparison_retains_precision_in_sqlite(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot';build_snapshot(export,out)
            db=DatabaseBackend(SQLiteDriver(out/'data.sqlite',out/'metadata.sqlite'),schemas=['GRID'])
            result=db.query_records('MEAS',filters={'VALUE':{'op':'gt','value':'1234567890123456.123456788'}})
            self.assertEqual([r['ID']for r in result['rows']],['001'])

    def test_mismatched_metadata_and_data_snapshots_are_rejected(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');first=root/'first';second=root/'second'
            build_snapshot(export,first)
            p=export/'data/GRID.MEAS/schema.json';m=json.loads(p.read_text());m['revision']='different';p.write_text(json.dumps(m))
            build_snapshot(export,second)
            db=DatabaseBackend(SQLiteDriver(second/'data.sqlite',first/'metadata.sqlite'),schemas=['GRID'])
            with self.assertRaises(Exception):db.list_tables()

    def test_low_disk_space_stops_before_chunk_commit(self):
        from unittest.mock import patch
        from collections import namedtuple
        Usage=namedtuple('Usage','total used free')
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            with patch('data_gateway.snapshot_builder.shutil.disk_usage',return_value=Usage(100,100,0)):
                with self.assertRaises(OSError):build_snapshot(export,out)
            self.assertFalse((out/'manifest.json').exists())

    def test_same_source_different_build_profiles_cannot_be_mixed(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');full=root/'full';meta=root/'meta'
            build_snapshot(export,full);build_snapshot(export,meta,groups={'full_metadata'})
            db=DatabaseBackend(SQLiteDriver(full/'data.sqlite',meta/'metadata.sqlite'),schemas=['GRID'])
            with self.assertRaises(Exception):db.list_tables()

    def test_failed_build_resumes_committed_chunks_without_duplicates(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            part=export/'data/GRID.OBJECTS/part-00000.jsonl.gz';original=part.read_bytes();part.write_bytes(original[:-2])
            with self.assertRaises(ValueError):build_snapshot(export,out)
            part.write_bytes(original);report=build_snapshot(export,out)
            self.assertEqual(report['rows'],4)
            db=DatabaseBackend(SQLiteDriver(out/'data.sqlite',out/'metadata.sqlite'),schemas=['GRID'])
            self.assertEqual(len(db.query_records('MEAS')['rows']),2)
            self.assertEqual(len(db.query_records('OBJECTS')['rows']),2)

    def test_catalog_describes_source_declaration_not_jdbc_display_width(self):
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp);export=self.fixture(root/'export');out=root/'snapshot'
            p=export/'data/GRID.MEAS/schema.json';schema=json.loads(p.read_text());schema['source_columns']=[{'COLUMN_NAME':'ID','DATA_TYPE':'VARCHAR','DATA_LENGTH':'30','DATA_PRECISION':None,'DATA_SCALE':'0','NULLABLE':'N'},{'COLUMN_NAME':'VALUE','DATA_TYPE':'DECIMAL','DATA_LENGTH':'22','DATA_PRECISION':'30','DATA_SCALE':'9','NULLABLE':'Y'}];schema['columns'][1]['encoding']='text';p.write_text(json.dumps(schema));build_snapshot(export,out)
            db=DatabaseBackend(SQLiteDriver(out/'data.sqlite',out/'metadata.sqlite'),schemas=['GRID']);columns=db.describe_table('MEAS')['columns']
            self.assertIsNone(columns[0]['precision']);self.assertEqual(columns[0]['length'],30);self.assertFalse(columns[0]['nullable'])
            self.assertEqual(columns[1]['precision'],30)
            self.assertEqual(columns[1]['data_type'],'DECIMAL')
            self.assertEqual(columns[1]['storage_data_type'],'TEXT')
            self.assertEqual(columns[1]['source_encoding'],'text')

    def test_group_change_requires_new_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.fixture(root / 'export')
            out = root / 'snapshot'
            build_snapshot(export, out, groups={'full_metadata'})
            with self.assertRaisesRegex(ValueError, 'groups changed'):
                build_snapshot(export, out)
            db = DatabaseBackend(SQLiteDriver(metadata_path=out / 'metadata.sqlite'), schemas=['GRID'])
            self.assertEqual(db.query_records('MEAS')['rows'][0]['ID'], '001')

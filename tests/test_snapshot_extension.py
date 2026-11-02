import csv
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from tests import test_snapshot_builder
from data_gateway.snapshot_builder import build_snapshot
from data_gateway.snapshot_extension import extend_snapshot
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver


class SnapshotExtensionTests(unittest.TestCase):
    def fixtures(self, root):
        helper = test_snapshot_builder.SnapshotBuilderTests()
        base_export = helper.fixture(root/'base-export')
        extra_export = helper.fixture(root/'extra-export')
        with (extra_export/'export-scope.csv').open() as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            old = row['table']; row['table'] = 'EXTRA_'+old
            directory = extra_export/'data'/('GRID.'+old)
            for filename in ['schema.json', 'table.json']:
                p = directory/filename; d = json.loads(p.read_text()); d['table'] = row['table']; p.write_text(json.dumps(d))
            directory.rename(extra_export/'data'/('GRID.'+row['table']))
        with (extra_export/'export-scope.csv').open('w') as f:
            w = csv.DictWriter(f, fieldnames=['schema','table','decision']);w.writeheader();w.writerows(rows)
        base, extra = root/'base', root/'extra'
        build_snapshot(base_export, base); build_snapshot(extra_export, extra)
        return base, extra

    def test_extension_preserves_base_and_combines_both_storage_roles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base,extra=self.fixtures(root)
            before={p.name:p.read_bytes() for p in base.glob('*.sqlite')}
            report=extend_snapshot(base,extra,root/'merged')
            self.assertTrue(report['complete']);self.assertEqual(report['tables'],4);self.assertEqual(report['rows'],8)
            self.assertNotEqual(report['snapshot_id'],json.loads((base/'manifest.json').read_text())['snapshot_id'])
            backend=DatabaseBackend(SQLiteDriver(root/'merged/data.sqlite',root/'merged/metadata.sqlite'),schemas=['GRID'])
            for name in ['MEAS','OBJECTS','EXTRA_MEAS','EXTRA_OBJECTS']:
                self.assertEqual(backend.query_records(name)['rows'][0]['VALUE'],'1234567890123456.123456789')
                self.assertEqual(backend.describe_table(name)['primary_key'],['ID'])
            self.assertEqual(before,{p.name:p.read_bytes() for p in base.glob('*.sqlite')})

    def test_overlap_is_rejected_before_output_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base,extra=self.fixtures(root)
            with self.assertRaisesRegex(ValueError,'overlap'):
                extend_snapshot(base,base,root/'merged')
            self.assertFalse((root/'merged').exists())

    def test_mismatched_source_pair_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base,extra=self.fixtures(root)
            with sqlite3.connect(extra/'data.sqlite') as c:
                c.execute("UPDATE _dg_info SET value='wrong' WHERE key='snapshot_id'")
            with self.assertRaisesRegex(ValueError,'identity'):
                extend_snapshot(base,extra,root/'merged')
            self.assertFalse((root/'merged').exists())

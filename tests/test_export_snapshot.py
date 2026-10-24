import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from scripts.verify_dameng_export import verify_table

class ExportSnapshotTests(unittest.TestCase):
    def fixture(self, root):
        root.mkdir(exist_ok=True)
        schema=root/'schema.json';schema.write_text(json.dumps({'columns':[{'name':'ID'},{'name':'VALUE'}]}))
        part=root/'part-00000.jsonl.gz'
        with gzip.open(part,'wt',encoding='utf8')as f:f.write('["001", "1234567890.123456789"]\n[null, ""]\n')
        digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        (root/'SHA256SUMS').write_text(digest(schema)+'  schema.json\n'+digest(part)+'  '+part.name+'\n')
        (root/'table.json').write_text(json.dumps({'rows':2,'chunks':[{'file':part.name,'rows':2,'sha256':digest(part),'bytes':part.stat().st_size}]}))
        return part
    def test_complete_table_decodes_without_database(self):
        with tempfile.TemporaryDirectory()as d:
            p=Path(d);self.fixture(p);result=verify_table(p,{})
            self.assertEqual(result['rows'],2);self.assertEqual(result['status'],'verified')
    def test_truncated_local_file_is_rejected(self):
        with tempfile.TemporaryDirectory()as d:
            p=Path(d);part=self.fixture(p);part.write_bytes(part.read_bytes()[:-3])
            with self.assertRaises(ValueError):verify_table(p,{})
    def test_missing_finished_chunk_is_rejected(self):
        with tempfile.TemporaryDirectory()as d:
            p=Path(d);self.fixture(p).unlink()
            with self.assertRaises(ValueError):verify_table(p,{})
    def test_incomplete_table_is_not_verified(self):
        with tempfile.TemporaryDirectory()as d:
            self.assertIsNone(verify_table(Path(d),{}))
    def test_row_totals_must_match_manifest(self):
        with tempfile.TemporaryDirectory()as d:
            p=Path(d);self.fixture(p);m=json.loads((p/'table.json').read_text());m['rows']=3;(p/'table.json').write_text(json.dumps(m))
            with self.assertRaises(ValueError):verify_table(p,{})

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest


class DeploymentHealthTests(unittest.TestCase):
    def fixture(self,root):
        snapshot=root/'snapshot';snapshot.mkdir()
        for name in ['metadata','data']:
            with sqlite3.connect(snapshot/(name+'.sqlite')) as c:
                c.execute('CREATE TABLE _dg_info(key TEXT PRIMARY KEY,value TEXT)')
                c.executemany('INSERT INTO _dg_info VALUES(?,?)',[('state','complete'),('snapshot_id','same'),('bundle_id','bundle')])
        cfg={'data_backend':'database','database':{'driver':'sqlite','source_id':'fixture','data_path':str(snapshot/'data.sqlite'),
            'metadata_path':str(snapshot/'metadata.sqlite'),'schemas':['SG_DATACENTER']},'limits':{'cache_path':str(root/'cache.sqlite')}}
        path=root/'gateway.json';path.write_text(json.dumps(cfg));return path,snapshot

    def test_sqlite_pair_verified_without_scanning_business_tables(self):
        from data_gateway.deployment_health import check_configuration
        with tempfile.TemporaryDirectory() as d:
            path,snapshot=self.fixture(Path(d))
            r=check_configuration(path,'sqlite',check_engines=False)
            self.assertEqual(r['status'],'passed');self.assertEqual(r['backend'],'sqlite')
            self.assertTrue(r['snapshot_pair_verified'])
            self.assertFalse(r['business_coverage_verified'])
            with sqlite3.connect(snapshot/'data.sqlite') as c:c.execute("UPDATE _dg_info SET value='other' WHERE key='snapshot_id'")
            with self.assertRaisesRegex(ValueError,'snapshot'):check_configuration(path,'sqlite',check_engines=False)

    def test_backend_mismatch_and_missing_credentials_fail_before_launch(self):
        from data_gateway.deployment_health import check_configuration
        with tempfile.TemporaryDirectory() as d:
            path,_=self.fixture(Path(d))
            with self.assertRaisesRegex(ValueError,'backend'):check_configuration(path,'dameng',check_engines=False)
            cfg=json.loads(path.read_text());cfg['database']={'driver':'dameng','source_id':'fixture','credentials_file':'missing.json','schemas':['SG_DATACENTER']}
            path.write_text(json.dumps(cfg))
            with self.assertRaises(ValueError):check_configuration(path,'dameng',check_engines=False)

import json
from pathlib import Path
import tempfile
import unittest

from grid_database.binding import BindingStore


class SyntheticBindingConfigTests(unittest.TestCase):
    def fixture(self, root):
        config=root/'config';config.mkdir()
        suite=root/'suite';suite.mkdir()
        for name in ('data.sqlite','metadata.sqlite'):(suite/name).write_bytes(b'')
        path=config/'gateway.database.synthetic.json'
        document={'database':{'driver':'sqlite','origin':'synthetic','schemas':['SG_DATACENTER'],
            'data_path':'../suite/data.sqlite','metadata_path':'../suite/metadata.sqlite'}}
        path.write_text(json.dumps(document))
        return path,document

    def test_explicit_runtime_config_needs_no_acceptance_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path,document=self.fixture(root)
            store=BindingStore(root/'state',root);store.prepare(defaults={'name':'synthetic'})
            self.assertTrue(store.active()['available'])
            captured=store.capture()
            self.assertEqual(captured['origin'],'synthetic')
            self.assertEqual(captured['source_notes'],[])
            self.assertEqual(captured['source_id'],'synthetic-config')
            self.assertEqual(captured['data_path'],str((root/'suite/data.sqlite').resolve()))
            report=root/'docs/validation/synthetic-research-suite-20261111/report.json'
            report.parent.mkdir(parents=True);report.write_text('{invalid report')
            self.assertTrue(BindingStore(root/'state',root).active()['available'])
            self.assertEqual(store.active()['generation'],1)

    def test_invalid_explicit_config_does_not_fall_back_to_passed_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path,document=self.fixture(root)
            report=root/'docs/validation/synthetic-research-suite-20261111/report.json'
            report.parent.mkdir(parents=True)
            report.write_text(json.dumps({'status':'passed','origin':'synthetic','directory':str(root/'suite')}))
            document['database']['origin']='production';path.write_text(json.dumps(document))
            store=BindingStore(root/'state',root);store.prepare(defaults={'name':'synthetic'})
            self.assertFalse(store.active()['available'])
            self.assertEqual(store.capture()['unavailable_reason'],'synthetic_config_invalid')

    def test_removing_explicit_config_does_not_redirect_to_legacy_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path,_=self.fixture(root)
            store=BindingStore(root/'state',root);store.prepare(defaults={'name':'synthetic'})
            path.unlink()
            self.assertFalse(store.capture()['available'])
            self.assertEqual(store.capture()['unavailable_reason'],'synthetic_config_missing')

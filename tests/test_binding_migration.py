import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from grid_database.binding import BindingStore
from grid_database.binding_migration import migrate


class BindingMigrationTests(unittest.TestCase):
    def fixture(self, root):
        suite=root/'suite';suite.mkdir()
        for name in ('data.sqlite','metadata.sqlite'):(suite/name).write_bytes(b'')
        report=root/'docs/validation/synthetic-research-suite-20261111/report.json'
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({'status':'passed','origin':'synthetic','directory':str(suite)}))
        store=BindingStore(root/'state',root);store.prepare(defaults={'name':'synthetic'})
        return store,report

    def test_preview_and_apply_preserve_active_binding_and_disconnect_report(self):
        with tempfile.TemporaryDirectory() as folder:
            store,report=self.fixture(Path(folder))
            before=store.capture();active=store._active_path.read_bytes();bindings=store._bindings_path.read_bytes()
            preview=migrate(store)
            self.assertEqual(store._bindings_path.read_bytes(),bindings)
            result=migrate(store,apply=True,expected_revision=preview['revision'])
            self.assertEqual(result['status'],'applied')
            self.assertEqual(store._active_path.read_bytes(),active)
            self.assertEqual(Path(result['backup']).read_bytes(),bindings)
            report.unlink()
            self.assertEqual(store.capture(),before)
            self.assertEqual(migrate(store)['status'],'already_pinned')

    def test_stale_preview_or_write_failure_preserves_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            store,report=self.fixture(Path(folder));preview=migrate(store)
            store.switch('synthetic')
            with self.assertRaisesRegex(ValueError,'changed'):
                migrate(store,apply=True,expected_revision=preview['revision'])
            preview=migrate(store);bindings=store._bindings_path.read_bytes()
            with patch('grid_database.binding_migration.os.replace',side_effect=OSError('synthetic failure')):
                with self.assertRaises(OSError):migrate(store,apply=True,expected_revision=preview['revision'])
            self.assertEqual(store._bindings_path.read_bytes(),bindings)

    def test_missing_pinned_files_do_not_fall_back_to_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);store,report=self.fixture(root);preview=migrate(store)
            migrate(store,apply=True,expected_revision=preview['revision'])
            (root/'suite/data.sqlite').unlink()
            self.assertFalse(store.capture()['available'])
            self.assertEqual(store.capture()['unavailable_reason'],'suite_files_missing')

    def test_commit_failure_keeps_backup_and_original_bindings(self):
        import os
        with tempfile.TemporaryDirectory() as folder:
            store,_=self.fixture(Path(folder));preview=migrate(store)
            original=store._bindings_path.read_bytes();real_replace=os.replace
            def replace(source,target):
                if Path(target)==store._bindings_path:raise OSError('commit failed')
                return real_replace(source,target)
            with patch('grid_database.binding_migration.os.replace',side_effect=replace):
                with self.assertRaises(OSError):migrate(store,apply=True,expected_revision=preview['revision'])
            self.assertEqual(store._bindings_path.read_bytes(),original)
            backup=store._bindings_path.with_name('bindings-before-'+preview['revision']+'.json')
            self.assertEqual(backup.read_bytes(),original)
            self.assertEqual(list(store._bindings_path.parent.glob('*.tmp')),[])

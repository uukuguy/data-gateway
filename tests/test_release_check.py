"""Release acceptance rejects missing providers and editable worktree leakage."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from data_gateway.release_check import MODULES, check_distribution


class ReleaseCheckTests(unittest.TestCase):
    def test_missing_provider_is_rejected(self):
        distribution=SimpleNamespace(files=[],version='test',locate_file=lambda item:item)
        with patch('data_gateway.release_check.importlib.metadata.distribution',return_value=distribution), \
             patch('data_gateway.release_check.importlib.import_module',side_effect=ModuleNotFoundError('grid_database')):
            with self.assertRaises(ModuleNotFoundError):check_distribution()

    def test_import_from_outside_distribution_is_rejected(self):
        distribution=SimpleNamespace(files=[],version='test',locate_file=lambda item:item)
        with patch('data_gateway.release_check.importlib.metadata.distribution',return_value=distribution), \
             patch('data_gateway.release_check.importlib.import_module',return_value=SimpleNamespace(__file__='/worktree/data_gateway/__init__.py')):
            with self.assertRaisesRegex(RuntimeError,'not owned'):check_distribution()

    def test_all_provider_modules_must_belong_to_wheel(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            files={name:Path(name.replace('.','/'))/'__init__.py' for name in MODULES}
            for path in files.values():
                target=root/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text('')
            distribution=SimpleNamespace(files=list(files.values()),version='test',locate_file=lambda item:root/item)
            with patch('data_gateway.release_check.importlib.metadata.distribution',return_value=distribution), \
                 patch('data_gateway.release_check.importlib.import_module',side_effect=lambda name:SimpleNamespace(__file__=str(root/files[name]))):
                self.assertEqual(check_distribution()['status'],'passed')
                distribution.files=[p for p in distribution.files if not str(p).startswith('grid_database/')]
                with self.assertRaisesRegex(RuntimeError,'not owned'):check_distribution()

    def test_national_provider_missing_from_wheel_is_rejected(self):
        files={name:Path(name.replace('.', '/'))/'__init__.py' for name in MODULES}
        distribution=SimpleNamespace(files=list(files.values()),version='test',locate_file=lambda item:Path('/wheel')/item)
        def load(name):
            if name.startswith('epri_national_dispatch_bus'):
                raise ModuleNotFoundError(name)
            return SimpleNamespace(__file__=str(Path('/wheel')/files[name]))
        with patch('data_gateway.release_check.importlib.metadata.distribution',return_value=distribution), patch('data_gateway.release_check.importlib.import_module',side_effect=load):
            with self.assertRaises(ModuleNotFoundError):check_distribution()

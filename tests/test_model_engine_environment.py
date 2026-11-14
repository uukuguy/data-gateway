import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class ModelEngineEnvironmentTests(unittest.TestCase):
    def test_worker_includes_sibling_provider_sources_without_sdk_packages(self):
        from data_gateway import model_engines
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / 'src'
            (root / 'data_gateway').mkdir(parents=True)
            (root / 'data_gateway/model_engine_worker.py').write_text('')
            provider = Path(d) / 'providers/grid-database/src'
            (provider / 'grid_database').mkdir(parents=True)
            with patch.dict(os.environ, {'DATA_GATEWAY_ENGINE_SOURCE_ROOT': str(root)}):
                env = model_engines.worker_environment()
            self.assertEqual(env['PYTHONPATH'].split(os.pathsep), [str(root.resolve()), str(provider.resolve())])

    def test_installed_runtime_uses_only_explicit_application_source(self):
        from data_gateway import model_engines
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'src';(root/'data_gateway').mkdir(parents=True)
            (root/'data_gateway/model_engine_worker.py').write_text('')
            with patch.object(model_engines,'__file__','/opt/app/.venv/lib/python3.12/site-packages/data_gateway/model_engines.py'),\
                 patch.dict(os.environ,{'DATA_GATEWAY_ENGINE_SOURCE_ROOT':str(root),'PYTHONPATH':'/opt/app/.venv/lib/python3.12/site-packages'}):
                env=model_engines.worker_environment()
            self.assertEqual(env['PYTHONPATH'],str(root.resolve()))
            self.assertEqual(env['DATA_GATEWAY_ENGINE_WORKER'],'1')

    def test_site_packages_cannot_be_used_as_an_engine_source_root(self):
        from data_gateway import model_engines
        with patch.object(model_engines,'__file__','/opt/app/.venv/lib/python3.12/site-packages/data_gateway/model_engines.py'),\
             patch.dict(os.environ,{},clear=False):
            with patch.dict(os.environ,{'DATA_GATEWAY_ENGINE_SOURCE_ROOT':''}):
                with self.assertRaisesRegex(ValueError,'source'):model_engines.worker_environment()

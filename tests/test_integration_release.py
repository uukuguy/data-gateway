import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts import prepare_integration_release as release


class IntegrationReleaseTests(unittest.TestCase):
    def test_copy_is_independent_and_snapshot_is_readonly_input_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'source'
            for name in ['src/data_gateway', 'providers', 'scripts', 'config', 'engines', 'runtime/dameng']:
                (root / name).mkdir(parents=True)
            (root / 'config/.cache').mkdir()
            (root / 'config/.cache/statistics.sqlite3').write_bytes(b'local-only')
            (root / 'src/data_gateway/code.py').write_text('original')
            (root / 'providers/plugin.py').write_text('provider-original')
            for name in ['pyproject.toml', 'uv.lock', 'README.md']:
                (root / name).write_text('test')
            (root / 'runtime/dameng/connection.json').write_text('{}')
            (root / 'config/gateway.database.sqlite.json').write_text(json.dumps({'database': {
                'metadata_path': '../snapshot/metadata.sqlite', 'data_path': '../snapshot/data.sqlite', 'snapshot_id': 'frozen'}}))
            target = Path(directory) / 'release'
            with patch.object(release, 'ROOT', root):
                release.prepare(target)
                offline = Path(directory) / 'offline'
                manifest = release.prepare(offline, offline_only=True)
                self.assertEqual(manifest['backends'], ['sqlite'])
                self.assertFalse((offline / 'runtime/dameng/connection.json').exists())
                with self.assertRaises(FileExistsError):
                    release.prepare(target)
            (root / 'src/data_gateway/code.py').write_text('changed')
            (root / 'providers/plugin.py').write_text('provider-changed')
            self.assertEqual((target / 'providers/plugin.py').read_text(), 'provider-original')
            self.assertEqual((target / 'src/data_gateway/code.py').read_text(), 'original')
            config = json.loads((target / 'config/gateway.database.sqlite.json').read_text())
            self.assertEqual(config['database']['data_path'], str((root / 'snapshot/data.sqlite').resolve()))
            self.assertEqual((target / 'runtime/dameng/connection.json').stat().st_mode & 0o777, 0o600)
            self.assertFalse((target / 'snapshot').exists())
            self.assertFalse((target / 'config/.cache').exists())
            manifest=json.loads((target/'release.json').read_text())
            self.assertIn('scripts', manifest['component_sha256'])
            self.assertIn('engines', manifest['component_sha256'])
            self.assertIn('config', manifest['component_sha256'])
            self.assertIn('pyproject.toml', manifest['files_sha256'])
            self.assertNotIn('runtime/dameng/connection.json', manifest['files_sha256'])
            from data_gateway.release_manifest import verify_release
            verify_release(target)
            from data_gateway.release_manifest import record_acceptance, verify_acceptance
            report={'status':'passed','runtime':{'status':'passed'},'resources':{'status':'passed'}}
            record_acceptance(target,report)
            self.assertEqual(verify_acceptance(target)['status'],'passed')
            saved=target/'acceptance/installed-check.json'
            saved.write_text('{}')
            with self.assertRaisesRegex(ValueError,'evidence'):
                verify_acceptance(target)
            (target/'scripts/new.py').write_text('changed')
            with self.assertRaisesRegex(ValueError, 'manifest'):
                verify_release(target)


    def test_failed_candidate_never_stops_current_service(self):
        from scripts import integration_gateway as gateway
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / 'release'; target.mkdir()
            (target / 'release.json').write_text('{}')
            state = root / 'service'; state.mkdir()
            (state / 'current.json').write_text('{"backend":"sqlite"}')
            with patch.object(gateway, 'STATE', state), \
                 patch('sys.argv', ['integration_gateway', '--release', str(target), '--backend', 'dameng', '--allow-real-source']), \
                 patch.object(gateway, 'start'), patch.object(gateway, 'stop') as stop, \
                 patch.object(gateway, 'verify', new=AsyncMock(side_effect=RuntimeError('offline'))):
                with self.assertRaisesRegex(RuntimeError, 'offline'):
                    gateway.main()
                stop.assert_called_once_with(target / 'runtime/candidate-dameng')
            self.assertEqual(json.loads((state / 'current.json').read_text())['backend'], 'sqlite')

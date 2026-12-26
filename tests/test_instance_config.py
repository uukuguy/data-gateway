from copy import deepcopy
import hashlib
import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from scripts.instance_config import rebase, launcher_arguments, reload_config

class InstanceConfigTests(unittest.TestCase):
    def test_rebase_preserves_registrations_and_user_policy(self):
        old='{"measurement":{"mode":"disabled"}}';new='{"measurement":{"mode":"dubbo_diagnostic"}}'
        active={'base':hashlib.sha256(old.encode()).hexdigest(),'entries':[{'path':'private-registration'}],
                'policy':{'providers':{'epri-service-bus':False},'provider_lifecycle':{'epri-service-bus':{'offline_order':5}}}}
        original=deepcopy(active);result=rebase(active,old,new)
        self.assertEqual(active,original);self.assertEqual(result['entries'],original['entries']);self.assertEqual(result['policy'],original['policy'])
        self.assertEqual(result['base'],hashlib.sha256(new.encode()).hexdigest())
    def test_mismatched_applied_config_is_not_silently_accepted(self):
        with self.assertRaises(ValueError):rebase({'base':'wrong'},'old','new')
    def test_launcher_uses_declared_ports_without_shell(self):
        settings={'host':'127.0.0.1','public_host':'127.0.0.1','port':19001,'workbench_port':19787,'environment':'local_integration','environment_variables':{}}
        args=launcher_arguments('/release','/state',settings)
        self.assertIn('19001',args);self.assertIn('19787',args);self.assertIn('/state/.gateway.applied.json',args)
        self.assertNotIn('18001',args)

class ReloadSafetyTests(unittest.TestCase):
    def test_unfinished_publication_blocks_rebase_before_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            directory = state / 'toolset-management'
            directory.mkdir()
            journal = directory / 'publication-transaction.json'
            journal.write_text('{}')
            with patch('scripts.integration_gateway.stop') as stop:
                with self.assertRaisesRegex(ValueError, 'Pending tool publication'):
                    reload_config(state)
                stop.assert_not_called()
            self.assertTrue(journal.is_file())


    def test_unchanged_configuration_does_not_stop_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('scripts.instance_config.check', return_value=({}, {}, {'changed':False,'source':'desired.json'})):
                with patch('scripts.integration_gateway.stop') as stop:
                    self.assertEqual(reload_config(Path(folder))['status'], 'unchanged')
                    stop.assert_not_called()

    def test_preflight_failure_does_not_stop_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('scripts.instance_config.check', side_effect=ValueError('invalid config')):
                with patch('scripts.integration_gateway.stop') as stop:
                    with self.assertRaises(ValueError):reload_config(Path(folder))
                    stop.assert_not_called()

if __name__=='__main__':unittest.main()

class CandidateIntegrityTests(unittest.TestCase):
    def test_corrupt_candidate_is_rejected_before_stop_or_config_inspection(self):
        from scripts.instance_config import reload_config
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);candidate=root/'candidate';candidate.mkdir()
            (candidate/'release.json').write_text(json.dumps({'manifest_version':1}))
            with patch('scripts.integration_gateway.stop') as stop, patch('scripts.instance_config.inspect_config') as inspect:
                with self.assertRaisesRegex(ValueError,'manifest'):
                    reload_config(root,candidate)
                stop.assert_not_called();inspect.assert_not_called()

    def test_legacy_candidate_is_reported_as_unverified(self):
        from scripts.instance_config import candidate_integrity
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'release.json').write_text('{}')
            self.assertEqual(candidate_integrity(root)['status'],'legacy_unverified')

class ReloadRollbackIdentityTests(unittest.TestCase):
    def test_failed_candidate_restores_identity_binding_and_configuration(self):
        from unittest.mock import AsyncMock
        from scripts.instance_config import digest
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'toolset-management').mkdir()
            (root/'providers/grid-default').mkdir(parents=True)
            files={'gateway.sqlite.json':{'new':True},'.gateway.applied.json':{'old':True},'launcher.json':{},'.launcher.applied.json':{},
                   'current.json':{'release_path':'/old','backend':'sqlite'},'connection.json':{'headers':{'Authorization':'old'}},
                   'instance-id.json':{'id':'original'},'connection-secrets.json':{'secret':'original'},
                   'providers/grid-default/active-binding.json':{'name':'synthetic','generation':15},
                   'toolset-management/active.json':{'base':digest('old'),'entries':[],'policy':{}}}
            for name,value in files.items():(root/name).write_text(json.dumps(value))
            (root/'management-token').write_text('original-token')
            protected=['instance-id.json','management-token','connection-secrets.json','connection.json','providers/grid-default/active-binding.json']
            expected={name:(root/name).read_bytes() for name in protected}
            new={'changed':True,'normalized':'new','configuration':{'new':True},'launcher':{},'release_path':'/new','published_tools':[]}
            calls=[]
            def start(release,state,launcher):
                calls.append(str(release))
                if str(release)=='/new':
                    for name in protected:(root/name).write_text('{}')
                else:
                    for name in protected:self.assertEqual((root/name).read_bytes(),expected[name])
                return {'supervisor_pid':1}
            with patch('scripts.instance_config.check',return_value=(files['current.json'],{'normalized':'old'},new)), patch('scripts.integration_gateway.stop'), patch('scripts.instance_config.start',side_effect=start), patch('scripts.instance_config.verify',new=AsyncMock(side_effect=RuntimeError('candidate failure'))):
                with self.assertRaisesRegex(RuntimeError,'candidate failure'):reload_config(root,Path('/new'))
            self.assertEqual(calls,['/new','/old'])
            self.assertEqual(json.loads((root/'.gateway.applied.json').read_text()),{'old':True})

    def test_manifest_write_failure_reverts_candidate(self):
        from unittest.mock import AsyncMock
        from scripts.instance_config import atomic, digest
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'toolset-management').mkdir()
            old = {'release_path': '/old', 'release_version': 'original'}
            active = {'base': digest('old'), 'policy': {'providers': {'held': False}}, 'entries': []}
            for name, content in {
                'gateway.sqlite.json': {'v': 2}, '.gateway.applied.json': {'v': 1},
                'launcher.json': {}, '.launcher.applied.json': {}, 'current.json': old,
                'connection.json': {'headers': {}}, 'toolset-management/active.json': active,
            }.items():
                atomic(root/name, content)
            candidate = dict(changed=True, normalized='new', configuration={'v': 2}, launcher={},
                             release_path='/new', published_tools=[], release_info={}, bus_configured=False)
            def fail_manifest(path, value):
                atomic(path, value)
                if path == root/'current.json' and value['release_path'] == '/new':
                    raise OSError('manifest sync failed')
            with patch('scripts.instance_config.check', return_value=(old, {'normalized':'old'}, candidate)), \
                 patch('scripts.integration_gateway.stop'), \
                 patch('scripts.instance_config.start', side_effect=[{'supervisor_pid': 2}, {'supervisor_pid': 3}]) as start, \
                 patch('scripts.instance_config.verify', new=AsyncMock(return_value=0)), \
                 patch('scripts.instance_config.atomic', side_effect=fail_manifest):
                with self.assertRaisesRegex(OSError, 'manifest sync failed'):
                    reload_config(root, Path('/new'))
            self.assertEqual([str(c.args[0]) for c in start.call_args_list], ['/new','/old'])
            self.assertEqual(json.loads((root/'current.json').read_text()), dict(old, supervisor_pid=3))
            self.assertEqual(json.loads((root/'toolset-management/active.json').read_text()), active)
            self.assertEqual(json.loads((root/'.gateway.applied.json').read_text()), {'v':1})

    def test_bridge_port_change_requires_matching_applied_fingerprint(self):
        from scripts.instance_config import digest
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state/'toolset-management').mkdir()
            for name, data in {
                'current.json': {'release_path':'/old'},
                '.gateway.applied.json': {'url':'http://fixture:19021'},
                '.launcher.applied.json': {},
                'toolset-management/active.json': {'base':digest('wrong-base')},
            }.items():
                (state/name).write_text(json.dumps(data))
            before = (state/'toolset-management/active.json').read_bytes()
            with patch('scripts.instance_config.inspect_config',return_value={'normalized':'http://fixture:19021'}), \
                 patch('scripts.integration_gateway.stop') as stop:
                with self.assertRaisesRegex(ValueError,'Applied checkpoint and registrations differ'):
                    reload_config(state)
                stop.assert_not_called()
            self.assertEqual(before,(state/'toolset-management/active.json').read_bytes())

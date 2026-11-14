"""Deployment must never regenerate operator configuration."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.integration_gateway import start
from scripts.instance_config import launcher_arguments, check
from scripts.instance_config import atomic, digest

class DeploymentSafetyTests(unittest.TestCase):
    def test_legacy_start_refuses_managed_instance_without_touching_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder)
            config=state/'gateway.sqlite.json';config.write_text('{"operator":"keep"}')
            (state/'.gateway.applied.json').write_text('{}')
            with patch('scripts.integration_gateway.subprocess.Popen') as process:
                with self.assertRaisesRegex(ValueError,'config-deploy'):
                    start(state/'missing-release','sqlite',state,18001,18787)
                process.assert_not_called()
            self.assertEqual(config.read_text(),'{"operator":"keep"}')

    def test_launcher_invalid_environment_rejected_before_start(self):
        launch={'host':'127.0.0.1','public_host':'127.0.0.1','port':18001,'workbench_port':18787,
                'environment':'local_integration','environment_variables':{'DATA_GATEWAY_STATE_DIR':'/other'}}
        with self.assertRaises(ValueError):launcher_arguments('/release','/state',launch)
        launch['environment_variables']={'TEST':5}
        with self.assertRaises(ValueError):launcher_arguments('/release','/state',launch)

class UpgradePreflightTests(unittest.TestCase):
    def test_new_release_validates_with_its_own_model_without_writing_instance(self):
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder);target=state/'new';target.mkdir()
            for name in ('release.json','scripts/serve_network.py','.venv/bin/python'):
                path=target/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('{}')
            atomic(state/'current.json',{'release_path':str(state/'old'),'backend':'sqlite'})
            atomic(state/'gateway.sqlite.json',{'operator':'keep'})
            atomic(state/'.gateway.applied.json',{'operator':'keep'})
            launch={'host':'127.0.0.1','public_host':'127.0.0.1','port':18001,'workbench_port':18787,'environment':'local_integration'}
            atomic(state/'launcher.json',launch);atomic(state/'.launcher.applied.json',launch)
            atomic(state/'toolset-management/active.json',{'base':digest('old-normalized'),'policy':{'providers':{'bus':False}}})
            before={str(p):p.read_bytes() for p in state.rglob('*.json')}
            with patch('scripts.instance_config.inspect_config',side_effect=[{'normalized':'old-normalized'},{'normalized':'new-normalized','published_tools':[],'bus_configured':True}] ) as inspect:
                _,_,result=check(state,target)
                self.assertEqual(inspect.call_args_list[0].args[0],state/'old')
                self.assertEqual(inspect.call_args_list[1].args[0],target.resolve())
                self.assertTrue(result['changed'])
                self.assertEqual(result['release_path'],str(target.resolve()))
            self.assertEqual(before,{str(p):p.read_bytes() for p in state.rglob('*.json')})

class UpgradeRollbackTests(unittest.TestCase):
    def test_start_failure_restores_applied_state_and_old_program(self):
        from scripts.instance_config import reload_config, read
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder);oldrelease=state/'old';target=state/'new'
            manifest={'release_path':str(oldrelease),'backend':'sqlite'}
            atomic(state/'current.json',manifest)
            oldconfig={'operator':'old'};desired={'operator':'edited'}
            atomic(state/'gateway.sqlite.json',desired);atomic(state/'.gateway.applied.json',oldconfig)
            launch={'operator':'old-launch'}
            atomic(state/'launcher.json',launch);atomic(state/'.launcher.applied.json',launch)
            active={'base':digest('old-normalized'),'entries':[{'keep':'registration'}],'policy':{'providers':{'bus':False}}}
            atomic(state/'toolset-management/active.json',active)
            atomic(state/'connection.json',{'headers':{'Authorization':'private-test-value'}})
            new={'changed':True,'release_path':str(target),'normalized':'new-normalized','configuration':desired,'launcher':launch,'published_tools':[],'bus_configured':True}
            with patch('scripts.instance_config.check',return_value=(manifest,{'normalized':'old-normalized'},new)):
                with patch('scripts.integration_gateway.stop'):
                    with patch('scripts.instance_config.start',side_effect=[RuntimeError('new program failed'),{'supervisor_pid':123}]) as start:
                        with self.assertRaisesRegex(RuntimeError,'new program failed'):reload_config(state,target)
                        self.assertEqual(start.call_args_list[0].args[0],target)
                        self.assertEqual(start.call_args_list[1].args[0],oldrelease)
            self.assertEqual(read(state/'.gateway.applied.json'),oldconfig)
            self.assertEqual(read(state/'gateway.sqlite.json'),desired)
            self.assertEqual(read(state/'toolset-management/active.json'),active)
            self.assertEqual(read(state/'current.json')['release_path'],str(oldrelease))

    def test_tool_listing_failure_restores_applied_state_and_old_program(self):
        from scripts.instance_config import reload_config, read
        with tempfile.TemporaryDirectory() as folder:
            state=Path(folder);oldrelease=state/'old';target=state/'new'
            manifest={'release_path':str(oldrelease),'backend':'sqlite'}
            atomic(state/'current.json',manifest)
            oldconfig={'operator':'old'};desired={'operator':'edited'}
            atomic(state/'gateway.sqlite.json',desired);atomic(state/'.gateway.applied.json',oldconfig)
            launch={'operator':'old-launch'}
            atomic(state/'launcher.json',launch);atomic(state/'.launcher.applied.json',launch)
            active={'base':digest('old-normalized'),'entries':[{'keep':'registration'}],'policy':{'providers':{'bus':False}}}
            atomic(state/'toolset-management/active.json',active)
            atomic(state/'connection.json',{'headers':{'Authorization':'private-test-value'}})
            new={'changed':True,'release_path':str(target),'normalized':'new-normalized','configuration':desired,'launcher':launch,'published_tools':[],'bus_configured':True}
            with patch('scripts.instance_config.check',return_value=(manifest,{'normalized':'old-normalized'},new)):
                with patch('scripts.integration_gateway.stop'):
                    with patch('scripts.instance_config.start',side_effect=[{'supervisor_pid':456},{'supervisor_pid':123}]) as start, patch('scripts.instance_config.verify',side_effect=RuntimeError('tool listing failed')):
                        with self.assertRaisesRegex(RuntimeError,'tool listing failed'):reload_config(state,target)
                        self.assertEqual(start.call_args_list[0].args[0],target)
                        self.assertEqual(start.call_args_list[1].args[0],oldrelease)
            self.assertEqual(read(state/'.gateway.applied.json'),oldconfig)
            self.assertEqual(read(state/'gateway.sqlite.json'),desired)
            self.assertEqual(read(state/'toolset-management/active.json'),active)
            self.assertEqual(read(state/'current.json')['release_path'],str(oldrelease))

if __name__=='__main__':unittest.main()

import tempfile
import unittest
from pathlib import Path

from data_gateway.container_cli import command, seed_presets


class ContainerCLITests(unittest.TestCase):
    def test_roles_share_deployment_paths_and_do_not_need_model_credentials(self):
        env={'DATA_GATEWAY_CONFIG':'/etc/data-gateway/gateway.json',
             'DATA_GATEWAY_SCAN_CONFIG':'/etc/data-gateway/scan.json',
             'DATA_GATEWAY_STATE_DIR':'/var/lib/data-gateway',
             'DATA_GATEWAY_MCP_URL':'http://gateway:8000/mcp'}
        gateway=command('gateway',[],env)
        self.assertIn('0.0.0.0',gateway);self.assertIn('/etc/data-gateway/gateway.json',gateway)
        scan=command('scan',[],env)
        self.assertIn('data_gateway.service_scan',scan);self.assertIn('/etc/data-gateway/scan.json',scan)
        self.assertIn('--check-only',command('check',[],env))
        ui=command('workbench',[],env)
        self.assertIn('0.0.0.0',ui);self.assertIn('http://gateway:8000/mcp',ui)
        self.assertIn('/var/lib/data-gateway/runs',ui)
        self.assertEqual(command('client',['discover'],env)[-1],'discover')
        with self.assertRaises(ValueError):command('unknown',[],env)

    def test_seed_presets_preserves_user_edits_across_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';source.mkdir();(source/'brief.json').write_text('{}')
            dest=root/'state/presets';seed_presets(source,dest)
            self.assertEqual((dest/'brief.json').read_text(),'{}')
            (dest/'brief.json').write_text('{"custom":true}')
            seed_presets(source,dest)
            self.assertEqual((dest/'brief.json').read_text(),'{"custom":true}')

    def test_workbench_cli_can_listen_on_container_interface(self):
        from unittest.mock import patch
        from data_gateway.client import main
        with tempfile.TemporaryDirectory() as directory:
            args=['data-gateway-client','--mcp-url','http://gateway:8000/mcp','serve','--host','0.0.0.0',
                  '--runs-dir',directory+'/runs','--presets-dir',directory+'/presets']
            with patch('sys.argv',args),patch('uvicorn.run') as run:
                self.assertEqual(main(),0)
                self.assertEqual(run.call_args.kwargs['host'],'0.0.0.0')

    def test_backend_parameter_selects_matching_gateway_and_workbench_configuration(self):
        for backend in ['sqlite','dameng']:
            env={'DATA_GATEWAY_BACKEND':backend}
            for role in ['gateway','workbench','client']:
                self.assertIn('/etc/data-gateway/gateway.'+backend+'.json',command(role,[],env))
        with self.assertRaises(ValueError):command('gateway',[],{'DATA_GATEWAY_BACKEND':'unknown'})

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from starlette.testclient import TestClient
from data_gateway.task_ui import create_task_app

ROOT=Path(__file__).resolve().parents[1]

class WorkbenchContractTests(unittest.TestCase):
    def test_asset_is_served_and_current_contract_is_required(self):
        with tempfile.TemporaryDirectory() as d:
            app=create_task_app(ROOT/'examples/synthetic/gateway.json',None,Path(d)/'runs',Path(d)/'presets')
            with TestClient(app) as client:
                self.assertEqual(client.get('/assets/workbench-contracts.js').status_code,200)
                html=client.get('/').text
                self.assertIn('page-guide',html)
                self.assertIn('tool-contract',html)

    def test_actions_ignore_unpublished_and_failed_data_continuations(self):
        module=ROOT/'src/data_gateway/assets/workbench-contracts.js'
        js=r'''
const fs=require('fs'),vm=require('vm');
vm.runInThisContext(fs.readFileSync(process.argv[1],'utf8'));
const guide={next_actions:[{tool:'read',arguments:{cursor:'exact'}},{tool:'hidden',arguments:{}}],
 recovery_actions:[{tool:'describe_gateway_contract',arguments:{concept:'quality'}}]};
const names=['read','describe_gateway_contract'];
const ok=GatewayGuidance.actions({status:'ok',provenance:{agent_guidance:guide}},names);
const err=GatewayGuidance.actions({status:'error',provenance:{agent_guidance:guide}},names);
if(ok.length!==2 || err.length!==1 || err[0].tool!=='describe_gateway_contract')throw Error('unsafe actions');
if(ok[0].arguments.cursor!=='exact')throw Error('reference changed');
if(GatewayGuidance.escape('<img onerror="x">').includes('<img'))throw Error('unescaped source');
if(!GatewayGuidance.policy('operator_required').includes('运维'))throw Error('missing policy');
'''
        result=subprocess.run(['node','-e',js,str(module)],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

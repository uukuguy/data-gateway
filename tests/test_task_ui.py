import json
from pathlib import Path
import tempfile
import unittest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


class TaskUITests(unittest.TestCase):
    def test_form_presets_save_export_and_same_origin_run_validation(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            app=create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets')
            with TestClient(app) as client:
                self.assertEqual(client.get('/').status_code,200)
                self.assertNotIn('DEEPSEEK_API_KEY',client.get('/api/config').text)
                saved=client.post('/api/presets',json={'name':'测试要求','requirements':{'delivery':{'format':'markdown'}}})
                self.assertEqual(saved.status_code,200)
                self.assertEqual(client.get('/api/presets').json()['presets'][0]['requirements']['delivery']['format'],'markdown')
                exported=client.post('/api/export',json={'kind':'skill','requirements':{}})
                self.assertIn('草稿',exported.text)
                self.assertEqual(client.post('/api/runs',json={'question':'测试','requirements':{}},headers={'origin':'https://other.example'}).status_code,403)
                self.assertEqual(client.get('/runs/not-a-run/report.html').status_code,404)

    def test_explicit_environment_labels(self):
        from unittest.mock import patch
        from data_gateway.task_ui import create_task_app
        labels = {'local_development':'本机研发', 'local_integration':'本机联调',
                  'remote_integration':'内网联调', 'offline_install':'离线验证', 'unknown':'环境未标明'}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_task_app(ROOT/'examples/synthetic/gateway.json', 'http://gateway:8000/mcp', root/'runs', root/'presets')
            for key, label in labels.items():
                with patch.dict('os.environ', {'DATA_GATEWAY_ENVIRONMENT':key}), TestClient(app) as client:
                    payload=client.get('/api/config').json()
                    self.assertEqual(payload['environment']['label'], label)
                    self.assertTrue(payload['build']['version'])
                    self.assertEqual(len(payload['build']['source_revision']), 12)
                    self.assertIn(payload['build']['source_revision'], payload['build']['display'])

    def test_config_identifies_actual_mcp_endpoint_and_stdio(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for url in [None,'http://gateway.example:8000/mcp']:
                app=create_task_app(ROOT/'examples/synthetic/gateway.json',url,root/'runs',root/'presets')
                with TestClient(app) as client:
                    info=client.get('/api/config').json()['gateway']
                    self.assertEqual(info['url'],url)
                    self.assertEqual(info['transport'],'streamable-http' if url else 'stdio')
                    self.assertEqual(info['config'],None if url else 'gateway.json')

    def test_http_config_advertises_network_host_and_public_override(self):
        from unittest.mock import patch
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            app=create_task_app(ROOT/'examples/synthetic/gateway.json','http://gateway:8000/mcp',root/'runs',root/'presets')
            with patch.dict('os.environ',{'DATA_GATEWAY_PUBLIC_URL':'','DATA_GATEWAY_PUBLIC_PORT':'18001'}):
                with TestClient(app,base_url='http://192.0.2.4:8787') as client:
                    info=client.get('/api/config').json()['gateway']
                    self.assertEqual(info['url'],'http://192.0.2.4:18001/mcp')
                    self.assertEqual(info['connection_url'],'http://gateway:8000/mcp')
            with patch.dict('os.environ',{'DATA_GATEWAY_PUBLIC_URL':'https://grid.example/mcp'}):
                with TestClient(app) as client:
                    self.assertEqual(client.get('/api/config').json()['gateway']['url'],'https://grid.example/mcp')

    def test_workbench_cases_are_durable_and_validate_shape(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            def app():return create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets')
            with TestClient(app()) as client:
                self.assertIn('语义目录',client.get('/').text)
                self.assertEqual(client.get('/analysis').status_code,200)
                saved=client.post('/api/mcp/cases',json={'name':'目录检查','tool':'find_operation_data','arguments':{}})
                self.assertEqual(saved.status_code,200)
                self.assertEqual(client.post('/api/mcp/cases',json={'name':'bad','tool':'x','arguments':[]}).status_code,400)
            with TestClient(app()) as client:
                self.assertEqual(client.get('/api/mcp/cases').json()['cases'][0]['name'],'目录检查')

    def test_manual_mcp_call_history_review_and_download_survive_restart(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            def app():
                return create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets')
            with TestClient(app()) as client:
                discovered=client.post('/api/mcp/discover',json={'query':'demo.load'})
                self.assertEqual(discovered.status_code,200,discovered.text)
                self.assertIn('get_operation_statistics',[t['name'] for t in discovered.json()['tools']])
                self.assertEqual(discovered.json()['data']['status'],'ok')
                bad=client.post('/api/mcp/call',json={'tool':'get_operation_series','arguments':{}})
                self.assertEqual(bad.status_code,400,bad.text)
                unknown=client.post('/api/mcp/call',json={'tool':'__unknown','arguments':{}})
                self.assertEqual(unknown.status_code,400)
                extra=client.post('/api/mcp/call',json={'tool':'find_operation_data','arguments':{'unexpected':1}})
                self.assertEqual(extra.status_code,400)
                called=client.post('/api/mcp/call',json={'tool':'get_operation_series','arguments':{
                    'data_ref':'demo.load','start_time':'2024-07-01T00:00:00+08:00','end_time':'2024-07-02T00:00:00+08:00'}})
                self.assertEqual(called.status_code,200,called.text)
                identifier=called.json()['id']
                self.assertIn('provenance',called.json()['response']['structuredContent'])
                state=client.get('/api/runs/'+identifier).json()
                self.assertEqual(state['kind'],'manual_mcp')
                saved=client.post('/api/runs/'+identifier+'/review',json={'verdict':'needs_followup','notes':'确认样本，待核准业务语义'})
                self.assertEqual(saved.status_code,200,saved.text)
                self.assertEqual(client.post('/api/runs/'+identifier+'/review',json={'verdict':'made_up'}).status_code,400)
                bundle=client.get('/runs/'+identifier+'/evidence.zip')
                self.assertEqual(bundle.status_code,200,bundle.text[:100])
                import io,zipfile
                with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
                    self.assertIn('review.json',archive.namelist())
                    self.assertIn('response.json',archive.namelist())
            with TestClient(app()) as client:
                listed=client.get('/api/runs').json()['runs']
                self.assertEqual(listed[0]['id'],identifier)
                self.assertEqual(listed[0]['review']['verdict'],'needs_followup')
                self.assertEqual(client.get('/api/runs/'+identifier).json()['status'],'complete')
                self.assertEqual(client.get('/api/runs/'+('a'*32)).status_code,404)
                self.assertEqual(client.post('/api/runs/'+('a'*32)+'/review',json={'verdict':'pass'}).status_code,404)
                self.assertEqual(client.post('/api/mcp/discover',json={},headers={'origin':'https://other.example'}).status_code,403)

    def test_cancel_active_model_run(self):
        import asyncio
        from data_gateway.task_ui import create_task_app
        async def slow_runner(*args,**kwargs):
            await asyncio.sleep(3600)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with TestClient(create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets',runner=slow_runner)) as client:
                identifier=client.post('/api/runs',json={'question':'测试取消','requirements':{}}).json()['id']
                cancelled=client.post('/api/runs/'+identifier+'/cancel',json={})
                self.assertEqual(cancelled.status_code,200,cancelled.text)
                self.assertEqual(client.get('/api/runs/'+identifier).json()['status'],'interrupted')
                self.assertEqual(client.post('/api/runs/'+('b'*32)+'/cancel',json={}).status_code,404)

    def test_web_run_reaches_runner_and_does_not_reject_its_own_queue(self):
        import time
        from unittest.mock import patch
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'GRID_AGENT_LLM_KEY_ENV':'WORKBENCH_TEST_NO_SUCH_KEY'}):
            root=Path(directory)
            with TestClient(create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets')) as client:
                identifier=client.post('/api/runs',json={'question':'缺凭据测试','requirements':{}}).json()['id']
                for _ in range(60):
                    state=client.get('/api/runs/'+identifier).json()
                    if state['status']=='failed':break
                    time.sleep(.03)
                self.assertEqual(state['status'],'failed')
                self.assertTrue((root/'runs'/identifier/'task.json').exists(),'runner must initialize instead of rejecting pre-created run.json')
                self.assertIn('WORKBENCH_TEST_NO_SUCH_KEY',json.dumps(state))

    def test_orphaned_running_state_is_persisted_as_interrupted(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);identifier='c'*32;run=root/'runs'/identifier;run.mkdir(parents=True)
            (run/'run.json').write_text(json.dumps({'status':'running','started_at':'2026-10-22T00:00:00+08:00','question':'服务重启前的任务'}))
            with TestClient(create_task_app(ROOT/'examples/synthetic/gateway.json',None,root/'runs',root/'presets')) as client:
                self.assertEqual(client.get('/api/runs/'+identifier).json()['status'],'interrupted')
                self.assertEqual(json.loads((run/'run.json').read_text())['status'],'interrupted')
                self.assertEqual(client.get('/runs/'+identifier+'/run.json').json()['status'],'interrupted')

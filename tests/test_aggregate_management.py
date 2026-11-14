import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from starlette.testclient import TestClient
from data_gateway.task_ui import create_task_app

class AggregateManagementTests(unittest.TestCase):
    def test_remote_status_allowed_mutations_blocked(self):
        from httpx import Response
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'DATA_GATEWAY_MANAGEMENT_TOKEN':'secret','DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT':'0'}):
            app=create_task_app(Path('examples/synthetic/gateway.json'), 'http://gateway:8000/mcp',Path(directory)/'runs',Path(directory)/'presets')
            with TestClient(app,client=('192.168.72.10',12345)) as client, patch('httpx.AsyncClient.post',new_callable=AsyncMock,return_value=Response(200,json={'configured':True,'tables':[]})) as upstream:
                response=client.post('/api/toolsets/manage',json={'action':'aggregate_status'})
                self.assertEqual(response.status_code,200)
                for action in ['aggregate_check','aggregate_rebuild']:
                    self.assertEqual(client.post('/api/toolsets/manage',json={'action':action}).status_code,403)
                self.assertEqual(upstream.await_count,1)

    def test_remote_cache_operations_can_be_enabled_without_toolset_mutations(self):
        from httpx import Response
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'DATA_GATEWAY_MANAGEMENT_TOKEN':'secret','DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT':'0','DATA_GATEWAY_ALLOW_REMOTE_CACHE_MANAGEMENT':'1'}):
            app=create_task_app(Path('examples/synthetic/gateway.json'), 'http://gateway:8000/mcp',Path(directory)/'runs',Path(directory)/'presets')
            with TestClient(app,client=('192.168.72.10',12345)) as client, patch('httpx.AsyncClient.post',new_callable=AsyncMock,return_value=Response(202,json={'accepted':True})):
                self.assertEqual(client.post('/api/toolsets/manage',json={'action':'aggregate_check'}).status_code,202)
                self.assertEqual(client.post('/api/toolsets/manage',json={'action':'set_activation','enabled':True}).status_code,403)
                self.assertEqual(client.post('/api/toolsets/manage',json={'action':'aggregate_check'},headers={'Origin':'https://other.invalid'}).status_code,403)

class BackgroundBudgetTests(unittest.TestCase):
    def test_build_budget_does_not_change_interactive_driver(self):
        from data_gateway.aggregate_management import AggregateManagement
        from types import SimpleNamespace
        import threading
        with tempfile.TemporaryDirectory() as directory:
            manager=object.__new__(AggregateManagement)
            manager.path=Path(directory)/'cache.sqlite3';manager._lock=threading.Lock();manager._job={'state':'running','tables':{}}
            backend=SimpleNamespace(driver=SimpleNamespace(name='dameng',timeout=20))
            observed=[]
            def build(b,*args,**kwargs):
                observed.append(b.driver.timeout)
                return {'failed':[]}
            with patch('data_gateway.aggregate_management.refresh_expired',side_effect=build):manager._run(backend,False,None)
            self.assertEqual(backend.driver.timeout,20)
            self.assertEqual(observed,[1800])

class SharedWorkbenchLayoutTests(unittest.TestCase):
    def test_cache_and_diagnostics_share_workbench_header_and_navigation(self):
        with tempfile.TemporaryDirectory() as directory:
            app=create_task_app(Path('examples/synthetic/gateway.json'),'http://gateway:8000/mcp',Path(directory)/'runs',Path(directory)/'presets')
            with TestClient(app) as client:
                for route,label in [('/cache','预处理缓存'),('/diagnostics','任务诊断')]:
                    html=client.get(route).text
                    self.assertIn('class="topbar"',html)
                    self.assertIn('aria-label="数据网关，返回能力总览"',html)
                    self.assertIn('href="/#overview"',html)
                    self.assertNotIn('← 返回工作台',html)
                    self.assertNotIn('返回 MCP 工作台',html)

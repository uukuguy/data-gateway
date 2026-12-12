import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from starlette.testclient import TestClient
from data_gateway.task_ui import create_task_app

class RemoteCatalogTests(unittest.TestCase):
    def test_remote_catalog_read_works_but_mutation_stays_blocked(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'DATA_GATEWAY_MANAGEMENT_TOKEN':'private-management','DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT':'0'}):
            p=Path(directory)
            app=create_task_app(root/'examples/synthetic/gateway.json','http://gateway:8000/mcp',p/'runs',p/'presets')
            from httpx import Response
            with TestClient(app, client=('192.168.72.10',12345)) as client, patch('httpx.AsyncClient.post',new_callable=AsyncMock,return_value=Response(200,json={'toolsets':[]})) as upstream:
                r=client.post('/api/toolsets/manage',json={'action':'catalog'})
                self.assertEqual(r.status_code,200,r.text)
                self.assertNotIn('private-management',r.text)
                blocked=client.post('/api/toolsets/manage',json={'action':'set_activation','enabled':True})
                self.assertEqual(blocked.status_code,403)
                self.assertEqual(upstream.await_count,1)

    def test_published_workbench_forwards_import(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'DATA_GATEWAY_MANAGEMENT_TOKEN':'private-management'}):
            import os
            os.environ.pop('DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT', None)
            p=Path(directory)
            app=create_task_app(root/'examples/synthetic/gateway.json','http://gateway:8000/mcp',p/'runs',p/'presets')
            from httpx import Response
            with TestClient(app, client=('192.168.72.10',12345)) as client, patch('httpx.AsyncClient.post',new_callable=AsyncMock,return_value=Response(200,json={'held_toolsets':['数据表目录与读取']})) as upstream:
                denied=client.post('/api/toolsets/manage',json={'action':'import_mcp','url':'http://127.0.0.1:18009/mcp','authorization':'operator-token'})
                self.assertEqual(denied.status_code,403)
                self.assertEqual(upstream.await_count,0)
                with patch.dict('os.environ',{'DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT':'1'}):
                    imported=client.post('/api/toolsets/manage',json={'action':'import_mcp','url':'http://127.0.0.1:18009/mcp','authorization':'operator-token'})
                self.assertEqual(imported.status_code,200,imported.text)
                self.assertNotIn('private-management',imported.text)
                self.assertNotIn('operator-token',imported.text)
                self.assertEqual(upstream.await_count,1)
                self.assertEqual(upstream.await_args.kwargs['json']['authorization'],'operator-token')

    def test_remote_binding_switch_and_service_mutations_require_explicit_opt_in(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'DATA_GATEWAY_MANAGEMENT_TOKEN':'private-management'}):
            import os
            os.environ.pop('DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT', None)
            p=Path(directory)
            app=create_task_app(root/'examples/synthetic/gateway.json','http://gateway:8000/mcp',p/'runs',p/'presets')
            from httpx import Response
            with TestClient(app, client=('192.168.72.10',12345)) as client, patch('httpx.AsyncClient.post',new_callable=AsyncMock,return_value=Response(200,json={'services':[]})) as upstream:
                self.assertEqual(client.get('/api/database-bindings').status_code,200)
                self.assertEqual(client.post('/api/database-bindings',json={'name':'sqlite'}).status_code,403)
                self.assertEqual(client.post('/api/mcp-services/manage',json={'action':'list'}).status_code,200)
                self.assertEqual(client.post('/api/mcp-services/manage',json={'action':'register','service_id':'s','url':'http://127.0.0.1:18010/mcp'}).status_code,403)
                self.assertEqual(upstream.await_count,1)
                with patch.dict('os.environ',{'DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT':'1'}):
                    self.assertEqual(client.post('/api/mcp-services/manage',json={'action':'register','service_id':'s','url':'http://127.0.0.1:18010/mcp'}).status_code,200)

    def test_workbench_token_protects_api_and_runs_while_keeping_health_open(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',{'DATA_GATEWAY_WORKBENCH_TOKEN':'wb-secret','DATA_GATEWAY_MANAGEMENT_TOKEN':'private-management'}):
            p=Path(directory)
            app=create_task_app(root/'examples/synthetic/gateway.json','http://gateway:8000/mcp',p/'runs',p/'presets')
            with TestClient(app) as client:
                self.assertEqual(client.get('/health').status_code,200)
                self.assertEqual(client.get('/api/config').status_code,200)
                self.assertEqual(client.get('/api/database-bindings').status_code,401)
                self.assertEqual(client.post('/api/mcp/call',json={'tool':'find_operation_data','arguments':{}}).status_code,401)
                self.assertEqual(client.post('/api/toolsets/manage',json={'action':'catalog'}).status_code,401)
                self.assertEqual(client.get('/api/runs').status_code,401)
                self.assertEqual(client.get('/api/database-bindings',headers={'Authorization':'Bearer wrong'}).status_code,401)
                self.assertEqual(client.get('/api/database-bindings',headers={'Authorization':'Bearer wb-secret'}).status_code,200)

    def test_remote_refresh_only_allows_existing_connection_and_server_ticket(self):
        root=Path(__file__).resolve().parents[1]
        env={'DATA_GATEWAY_MANAGEMENT_TOKEN':'private-management','DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT':'0','DATA_GATEWAY_ALLOW_REMOTE_MCP_REFRESH':'1'}
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',env):
            p=Path(directory);app=create_task_app(root/'examples/synthetic/gateway.json','http://gateway:8000/mcp',p/'runs',p/'presets')
            from httpx import Response
            with TestClient(app,client=('192.168.72.10',12345)) as client,patch('httpx.AsyncClient.post',new_callable=AsyncMock,return_value=Response(200,json={'status':'preview'})):
                r=client.post('/api/toolsets/manage',json={'action':'refresh_mcp','connection_id':'team'});self.assertEqual(r.status_code,200,r.text)
                r=client.post('/api/toolsets/manage',json={'action':'apply_mcp_refresh','ticket':'server-ticket','generation':'123'});self.assertEqual(r.status_code,200,r.text)
                for payload in [{'action':'refresh_mcp','url':'http://other/mcp'}, {'action':'refresh_mcp','connection_id':'team','overrides':{}}, {'action':'import_contract','document':{}}, {'action':'apply_mcp_refresh','ticket':'x','document':{}}]:
                    self.assertEqual(client.post('/api/toolsets/manage',json=payload).status_code,403)

class WorkbenchTargetIdentityTests(unittest.TestCase):
    def test_handshake_identity_is_target_scoped_and_missing_values_unknown(self):
        from types import SimpleNamespace
        from data_gateway.workbench import gateway_handshake
        session=SimpleNamespace(gateway_initialize={'serverInfo':{'name':'gateway','version':'2'},
            'capabilities':{'experimental':{'data-gateway/identity':{'instance_id':'remote','source_sha256':'digest'},
            'data-gateway/progressive-discovery':{'publication_revision':'pub','access_view_id':'scope','views_revision':'views'}}}})
        value=gateway_handshake(session)
        self.assertEqual((value['instance_id'],value['server_version'],value['source_sha256']),('remote','2','digest'))
        self.assertEqual((value['publication_revision'],value['access_view_id'],value['views_revision']),('pub','scope','views'))
        self.assertIsNone(value['dictionary_revision'])
        self.assertEqual(gateway_handshake(SimpleNamespace())['status'],'unknown')

    def test_workbench_fingerprint_includes_national_provider(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from data_gateway.source_revision import source_revision
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            national=root/'national';national.mkdir();(national/'fixture.py').write_text('one')
            with patch('epri_national_dispatch_bus.__file__',str(national/'__init__.py')):
                before=source_revision()
                (national/'fixture.py').write_text('two')
                self.assertNotEqual(before,source_revision())

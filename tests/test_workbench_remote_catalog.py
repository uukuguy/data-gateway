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

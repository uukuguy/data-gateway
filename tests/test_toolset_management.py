import json
from pathlib import Path
import tempfile
import unittest
from data_gateway.service import Gateway
from data_gateway.toolset_management import ToolsetManagement

class ManagementTests(unittest.TestCase):
 def test_publish_is_persistent_and_rejects_duplicate_without_change(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   gateway=Gateway.from_file(p);manager=ToolsetManagement(gateway,root/'state')
   tool={'name':'remote_read','description':'synthetic','inputSchema':{'type':'object'},'outputSchema':{'type':'object'},'annotations':{'readOnlyHint':True,'destructiveHint':False,'openWorldHint':False}}
   ticket=manager.remember({'kind':'mcp','url':'http://127.0.0.1:18009/mcp','environment_id':'synthetic'},{'remote_read':tool})
   request={'ticket':ticket,'connection_id':'team','toolset_id':'team','title':'团队工具','description':'团队数据','provider':'数据团队','version':'1','selections':{'remote_read':'remote_read'}}
   runtime=manager.publish(request)
   self.assertIn('remote_read',runtime.published)
   restarted=ToolsetManagement(gateway,root/'state')
   self.assertIn('remote_read',restarted.runtime.published)
   with self.assertRaises(ValueError):manager.publish(request)
   self.assertIn('remote_read',manager.runtime.published)

 def test_http_discover_publish_and_cross_origin_rejection(self):
  import asyncio
  from unittest.mock import AsyncMock,patch
  from starlette.testclient import TestClient
  from data_gateway.server import create_server
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):
    server=create_server(Gateway.from_file(p))
   tools={'remote_read':{'name':'remote_read','description':'synthetic','inputSchema':{'type':'object'},'outputSchema':{'type':'object'},'annotations':{'readOnlyHint':True,'destructiveHint':False,'openWorldHint':False}}}
   with patch('data_gateway.toolset_import.discover',new=AsyncMock(return_value=tools)):
    with TestClient(server.streamable_http_app()) as client:
     rejected=client.post('/admin/toolsets',json={'action':'discover'},headers={'Origin':'http://elsewhere.test'})
     self.assertEqual(rejected.status_code,403)
     result=client.post('/admin/toolsets',json={'action':'discover','url':'http://127.0.0.1:18009/mcp'})
     self.assertEqual(result.status_code,200)
     payload={'action':'register','ticket':result.json()['ticket'],'connection_id':'team','toolset_id':'team','title':'数据团队','description':'测试注册','provider':'数据方','version':'1','selections':{'remote_read':'remote_read'}}
     result=client.post('/admin/toolsets',json=payload)
     self.assertEqual(result.status_code,200,result.text)
     self.assertEqual(result.json()['status'],'imported')
     self.assertNotIn('remote_read',result.json()['published_tools'])
     self.assertNotIn('remote_read',{t.name for t in asyncio.run(server.list_tools())})
     duplicate=client.post('/admin/toolsets',json=payload)
     self.assertEqual(duplicate.status_code,400)
     opened=client.post('/admin/toolsets',json={'action':'set_activation','toolset_id':'team','enabled':True})
     self.assertEqual(opened.status_code,200,opened.text)
     self.assertIn('remote_read',opened.json()['published_tools'])
     self.assertIn('remote_read',{t.name for t in asyncio.run(server.list_tools())})
     closed=client.post('/admin/toolsets',json={'action':'set_activation','toolset_id':'team','enabled':False})
     self.assertNotIn('remote_read',{t.name for t in asyncio.run(server.list_tools())})

 def test_contract_preview_update_export_and_history_over_http(self):
  from copy import deepcopy
  from unittest.mock import patch
  from starlette.testclient import TestClient
  from data_gateway.server import create_server
  from test_registration_contract import document
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[]}))
   with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):server=create_server(Gateway.from_file(p))
   doc=document();doc['registration_id']='team.http-contract'
   with TestClient(server.streamable_http_app()) as client:
    preview=client.post('/admin/toolsets',json={'action':'validate_contract','document':doc}).json()['preview']
    result=client.post('/admin/toolsets',json={'action':'import_contract','document':doc,'generation':preview['generation']})
    self.assertEqual(result.status_code,200,result.text)
    exported=client.post('/admin/toolsets',json={'action':'export_contract','registration_id':'team.http-contract'}).json()
    self.assertEqual(exported['metadata']['owner']['team'],'数据维护组')
    exported['tools']=[]
    result=client.post('/admin/toolsets',json={'action':'import_contract','document':exported})
    self.assertEqual(result.status_code,400)
    preview=client.post('/admin/toolsets',json={'action':'validate_contract','document':exported}).json()['preview']
    result=client.post('/admin/toolsets',json={'action':'import_contract','document':exported,'generation':preview['generation'],'allow_removals':True})
    self.assertEqual(result.status_code,200,result.text)
    revisions=client.post('/admin/toolsets',json={'action':'history','registration_id':'team.http-contract'}).json()['revisions']
    self.assertEqual(len(revisions),2)

 def test_mcp_read_credential_cannot_publish_registrations(self):
  from unittest.mock import patch
  from starlette.testclient import TestClient
  from data_gateway.server import create_server,BearerMiddleware
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[]}))
   with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(root/'state')}):server=create_server(Gateway.from_file(p))
   with TestClient(BearerMiddleware(server.streamable_http_app(),'data-reader','registration-owner')) as client:
    blocked=client.post('/admin/toolsets',json={'action':'catalog'},headers={'Authorization':'Bearer data-reader'})
    self.assertEqual(blocked.status_code,401)
    allowed=client.post('/admin/toolsets',json={'action':'catalog'},headers={'Authorization':'Bearer registration-owner'})
    self.assertEqual(allowed.status_code,200)

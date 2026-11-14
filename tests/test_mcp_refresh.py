import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from data_gateway.toolset_management import ToolsetManagement
from data_gateway.service import Gateway

EFFECTS={'readOnlyHint':True,'destructiveHint':False,'openWorldHint':False}

def native(name='read_a',complete=True):
 t={'name':name,'description':'synthetic','inputSchema':{'type':'object','properties':{}}}
 if complete:t.update(outputSchema={'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok']},annotations=deepcopy(EFFECTS))
 return t

def classification(names=('read_a',),id='team_reads'):
 return {'contract_version':1,'provider':'测试团队','provider_id':'team','version':'1','toolsets':[{'id':id,'registration_id':'team:'+id,'title':'数据读取','description':'合成数据读取','tools':[{'name':n,'level':'business'} for n in names]}]}

def refresh(tools,previous=(),descriptor=None,seed=None,overrides=None,descriptor_error=None):
 from data_gateway.mcp_refresh import refresh_contract
 return refresh_contract({'tools':{t['name']:t for t in tools},'server':{'name':'team','version':'1'},'descriptor':descriptor,'descriptor_error':descriptor_error},
  connection_id='team',connection={'kind':'mcp','url':'http://127.0.0.1:9/mcp','environment_id':'synthetic'},environment_id='synthetic',previous=list(previous),classification=seed,overrides=overrides)

def docs(document):return document['registrations']

class MCPRefreshTests(unittest.TestCase):
 def initial(self,tools=None):return refresh(tools or [native()],seed=classification())[0]

 def test_absent_descriptor_preserves_existing_classification(self):
  before=self.initial();after,report=refresh([native()],docs(before))
  self.assertEqual(docs(after)[0]['id'],'team_reads')
  self.assertEqual(report['classification_status'],'preserved')
  self.assertEqual(docs(after)[0]['tools'][0]['name'],'read_a')

 def test_valid_descriptor_changes_groups_and_retires_old_group(self):
  before=self.initial();after,report=refresh([native()],docs(before),descriptor=classification(id='team_new'))
  groups={d['id']:d for d in docs(after)}
  self.assertEqual(report['classification_status'],'updated')
  self.assertEqual(groups['team_new']['tools'][0]['name'],'read_a')
  self.assertEqual(groups['team_reads']['tools'],[])
  self.assertTrue(groups['team_reads']['metadata']['mcp_refresh']['retired'])

 def test_bad_descriptor_or_read_failure_preserves_existing_groups(self):
  before=self.initial()
  invalid=classification(('missing',))
  for desc,error in [(invalid,None),(None,'分类资源读取失败')]:
   after,report=refresh([native()],docs(before),descriptor=desc,descriptor_error=error)
   self.assertEqual(docs(after)[0]['id'],'team_reads')
   self.assertEqual(report['classification_status'],'rejected')
   self.assertTrue(report['classification_message'])

 def test_duplicate_group_identity_is_not_accepted(self):
  before=self.initial();desc=classification();desc['toolsets'].append({**desc['toolsets'][0],'tools':['read_b']})
  after,report=refresh([native(),native('read_b')],docs(before),descriptor=desc)
  self.assertEqual(report['classification_status'],'rejected')
  self.assertEqual(report['unclassified'],['read_b'])

 def test_new_unclassified_and_incomplete_tools_are_visible_but_not_callable(self):
  before=self.initial();after,report=refresh([native(),native('read_b',False)],docs(before))
  self.assertEqual(report['unclassified'],['read_b'])
  self.assertNotIn('read_b',[t['name'] for d in docs(after) for t in d['tools']])
  pending=[x for d in docs(after) for x in d['metadata']['mcp_refresh']['pending_tools']]
  self.assertTrue(any(x['name']=='read_b' and x['reason']=='待分类' for x in pending))

 def test_reviewed_override_survives_refresh_but_not_native_contract_change(self):
  t=native(complete=False)
  overrides={'read_a':{'native_contract':{'inputSchema':t['inputSchema'],'outputSchema':None,'annotations':{}},'output_schema':{'type':'object'},'annotations':EFFECTS,'output_mode':'text_json_object','review_note':'合成测试人工核对'}}
  before,report=refresh([t],seed=classification(),overrides=overrides)
  self.assertEqual(report['ready'],['read_a'])
  after,report=refresh([t],docs(before));self.assertEqual(report['ready'],['read_a'])
  changed=deepcopy(t);changed['inputSchema']['properties']['code']={'type':'string'}
  after,report=refresh([changed],docs(after));self.assertEqual(report['ready'],[])
  self.assertIn('契约已变化',report['pending'][0]['reason'])

 def test_classification_does_not_change_provider_identity(self):
  before=self.initial();desc=classification();desc['provider_id']='other-team'
  after,report=refresh([native()],docs(before),descriptor=desc)
  self.assertEqual(report['classification_status'],'rejected')
  self.assertEqual(docs(after)[0]['metadata']['provider_id'],'team')

 def test_refresh_persists_pending_groups_and_activation_and_detects_real_deletion(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   m=ToolsetManagement(Gateway.from_file(p),Path(tmp)/'state');before,_=refresh([native(),native('read_b')],seed=classification(('read_a','read_b')))
   m.publish_contract(before,hold_new_toolsets=True);m.set_activation(toolset_id='team_reads',enabled=False)
   after,report=refresh([native()],docs(before));self.assertEqual(m.preview(after)['removed'],['read_b'])
   with self.assertRaisesRegex(ValueError,'removal'):m.publish_contract(after)
   m.publish_contract(after,allow_removals=True)
   m=ToolsetManagement(Gateway.from_file(p),Path(tmp)/'state');self.assertFalse(m.runtime.group_enabled('team_reads'))
   moved,_=refresh([native()],list(m.documents().values()),descriptor=classification(id='team_new'))
   self.assertEqual(m.preview(moved)['removed'],[])
   m.publish_contract(moved,hold_new_toolsets=True)
   self.assertFalse(m.runtime.group_enabled('team_reads'))
   self.assertFalse(m.runtime.group_enabled('team_new'))

class ReviewedExecutionTests(unittest.TestCase):
 def test_reviewed_text_json_runs_through_runtime_and_rejects_drift(self):
  from types import SimpleNamespace
  from unittest.mock import patch
  from mcp.types import Tool,CallToolResult,TextContent
  from mcp.server.fastmcp.exceptions import ToolError
  from data_gateway.mcp_session_pool import _invoke,_Call
  t=native(complete=False)
  override={'native_contract':{'inputSchema':t['inputSchema'],'outputSchema':None,'annotations':{}},'output_schema':{'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok']},'annotations':EFFECTS,'output_mode':'text_json_object','review_note':'合成测试返回值已核对'}
  document,_=refresh([t],seed=classification(),overrides={'read_a':override});item=docs(document)[0]['tools'][0]
  class Session:
   called=0
   tool=Tool(**t)
   response=CallToolResult(content=[TextContent(type='text',text='{"ok":true}')])
   async def list_tools(self,**kw):return SimpleNamespace(tools=[self.tool],nextCursor=None)
   async def call_tool(self,*args,**kw):self.called+=1;return self.response
  session=Session();owner=SimpleNamespace(session=session)
  async def invoke(*args):return await _invoke(owner,_Call(item,'read_a',{}, {},{},None),10)
  async def check():
   with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
    m=ToolsetManagement(Gateway.from_file(p),Path(tmp)/'state');runtime=m.publish_contract(document)
    with patch('data_gateway.mcp_session_pool.POOL.invoke',side_effect=invoke):
     result=await runtime.call('read_a',{});self.assertEqual(result.structuredContent,{'ok':True})
     session.response=CallToolResult(content=[TextContent(type='text',text='{"ok":"wrong"}')])
     with self.assertRaisesRegex(ToolError,'output contract'):await runtime.call('read_a',{})
     session.response=CallToolResult(isError=True,content=[TextContent(type='text',text='upstream error')])
     self.assertTrue((await runtime.call('read_a',{})).isError)
     session.response=CallToolResult(content=[TextContent(type='text',text='[]')])
     with self.assertRaisesRegex(ToolError,'JSON object'):await runtime.call('read_a',{})
     session.tool=Tool(**native())
     calls=session.called
     with self.assertRaisesRegex(ToolError,'contract changed'):await runtime.call('read_a',{})
     self.assertEqual(session.called,calls)
  asyncio.run(check())

class RefreshHTTPTests(unittest.TestCase):
 def test_preview_publish_refresh_preserves_policy_and_failed_discovery_keeps_catalog(self):
  from unittest.mock import AsyncMock,patch
  from starlette.testclient import TestClient
  from data_gateway.server import create_server
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):server=create_server(Gateway.from_file(p))
   discovery={'tools':{'read_a':native()},'server':{'name':'team'},'descriptor':None}
   with TestClient(server.streamable_http_app()) as client,patch('data_gateway.toolset_import.inspect_mcp',new=AsyncMock(return_value=discovery)),patch('data_gateway.toolset_import.discover',new=AsyncMock(return_value=discovery['tools'])):
    r=client.post('/admin/toolsets',json={'action':'refresh_mcp','url':'http://127.0.0.1:9/mcp','connection_id':'team','classification':classification()})
    self.assertEqual(r.status_code,200,r.text);plan=r.json();self.assertIn('document',plan)
    self.assertEqual(len(server.toolset_runtime.tools),0)
    r=client.post('/admin/toolsets',json={'action':'import_contract','document':plan['document'],'generation':plan['preview']['generation']});self.assertEqual(r.status_code,200,r.text)
    r=client.post('/admin/toolsets',json={'action':'refresh_mcp','connection_id':'team'});self.assertEqual(r.status_code,200,r.text)
    self.assertEqual(r.json()['refresh']['classification_status'],'preserved')
    refreshed=r.json()
    r=client.post('/admin/toolsets',json={'action':'apply_mcp_refresh','ticket':refreshed['ticket'],'generation':refreshed['preview']['generation']})
    self.assertEqual(r.status_code,200,r.text)
    self.assertEqual(client.post('/admin/toolsets',json={'action':'apply_mcp_refresh','ticket':refreshed['ticket']}).status_code,400)
    self.assertFalse(server.toolset_runtime.group_enabled('team_reads'))
    count=len(server.toolset_runtime.tools)
    with patch('data_gateway.toolset_import.inspect_mcp',new=AsyncMock(side_effect=ValueError('上游不可达'))):
     r=client.post('/admin/toolsets',json={'action':'refresh_mcp','connection_id':'team'});self.assertEqual(r.status_code,400)
    self.assertEqual(len(server.toolset_runtime.tools),count)

 def test_resource_read_error_is_reported_separately_from_absence(self):
  from types import SimpleNamespace
  from data_gateway.toolset_import import _descriptor
  class Session:
   def get_server_capabilities(self):return SimpleNamespace(resources={})
   async def list_resources(self,**kw):return SimpleNamespace(resources=[SimpleNamespace(uri='data-gateway://toolsets')],nextCursor=None)
   async def read_resource(self,uri):raise ValueError('synthetic unavailable')
  descriptor,error=asyncio.run(_descriptor(Session(),with_status=True))
  self.assertIsNone(descriptor);self.assertTrue(error)

class RefreshSnapshotTests(unittest.TestCase):
 def test_pending_tool_changes_invalidate_preview(self):
  from data_gateway.mcp_refresh import verify_refresh_snapshot
  old,_=refresh([native(),native('pending',False)],seed=classification(('read_a','pending')))
  changed=native('pending',False);changed['inputSchema']={'type':'object','required':['new_arg']}
  with self.assertRaisesRegex(ValueError,'重新刷新'):
   verify_refresh_snapshot(docs(old),{'team':{'read_a':native(),'pending':changed}})

 def test_reviewed_adapter_cannot_relabel_existing_native_effects(self):
  from data_gateway.mcp_adaptation import validate_adapter
  item={'input_schema':{'type':'object'},'output_schema':{'type':'object'},'annotations':EFFECTS}
  adapter={'native_contract':{'inputSchema':item['input_schema'],'outputSchema':None,'annotations':{'readOnlyHint':False}},'output_mode':'text_json_object','review_note':'synthetic'}
  with self.assertRaisesRegex(ValueError,'annotations'):validate_adapter(adapter,item)

class ClassificationPolicyTests(unittest.TestCase):
 def test_same_group_and_provider_activation_survive_valid_category_update(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   gateway=Gateway.from_file(p);m=ToolsetManagement(gateway,Path(tmp)/'state')
   before,_=refresh([native()],seed=classification());m.publish_contract(before,hold_new_toolsets=True)
   m.set_activation(toolset_id='team_reads',enabled=True);m.set_activation(provider_id='team',enabled=False)
   desc=classification();desc['toolsets'][0]['title']='更新后的名称'
   after,report=refresh([native()],list(m.documents().values()),descriptor=desc)
   m.publish_contract(after,hold_new_toolsets=True)
   self.assertTrue(m.runtime.admitted['team_reads'])
   self.assertTrue(m.policy['toolsets']['team_reads'])
   self.assertNotIn('read_a',m.runtime.published)
   self.assertEqual(m.runtime.groups['team_reads'].definition.title,'更新后的名称')

class PendingProviderTests(unittest.TestCase):
 def test_helpers_can_be_tested_while_all_business_tools_are_pending(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   c=classification(('helper',));c['toolsets']=[];c['toolsets'].append({'id':'team_helpers','registration_id':'team:helpers','title':'辅助','description':'测试辅助','tools':[{'name':'helper','level':'provider_global'}]})
   initial,_=refresh([native('helper')],seed=c)
   document,report=refresh([native(complete=False),native('helper')],previous=docs(initial))
   self.assertEqual(report['unclassified'],['read_a'])
   m=ToolsetManagement(Gateway.from_file(p),Path(tmp)/'state');m.publish_contract(document,hold_new_toolsets=True)
   self.assertIn('team_helpers',{g['id'] for g in m.runtime.catalog()['toolsets']})
   self.assertIn('helper',m.runtime.published)
   self.assertNotIn('read_a',m.runtime.published)
   m.set_activation(provider_id='team',enabled=False)
   self.assertNotIn('helper',m.runtime.published)

class ManualNativeVerificationTests(unittest.TestCase):
 def test_tool_without_output_schema_can_be_inspected_and_called_without_being_published(self):
  from contextlib import asynccontextmanager
  from types import SimpleNamespace
  from unittest.mock import AsyncMock,patch
  from mcp.types import CallToolResult,TextContent
  from starlette.testclient import TestClient
  from data_gateway.server import create_server
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[]}))
   with patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):server=create_server(Gateway.from_file(p))
   raw=native(complete=False);discovery={'tools':{'read_a':raw},'server':{'name':'team'},'descriptor':None}
   session=SimpleNamespace(call_tool=AsyncMock(return_value=CallToolResult(content=[TextContent(type='text',text='{"ok":true}')])) )
   @asynccontextmanager
   async def connect(*args,**kwargs):yield SimpleNamespace(session=session)
   with TestClient(server.streamable_http_app()) as client,patch('data_gateway.toolset_import.inspect_mcp',new=AsyncMock(return_value=discovery)),patch('data_gateway.toolset_import.discover',new=AsyncMock(return_value=discovery['tools'])),patch('data_gateway.mcp_provider_connection.connect_mcp_provider',new=connect):
    plan=client.post('/admin/toolsets',json={'action':'refresh_mcp','url':'http://127.0.0.1:9/mcp','connection_id':'team','classification':classification()}).json()
    r=client.post('/admin/toolsets',json={'action':'import_contract','document':plan['document']});self.assertEqual(r.status_code,200,r.text)
    r=client.post('/admin/toolsets',json={'action':'inspect_upstream_tools','connection_id':'team'});self.assertEqual(r.status_code,200,r.text)
    tool=r.json()['tools'][0]
    r=client.post('/admin/toolsets',json={'action':'verify_upstream_tool','connection_id':'team','name':'read_a','fingerprint':tool['verification_fingerprint'],'arguments':{}})
    self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['output_validation'],'not_provided');self.assertFalse(r.json()['response'].get('isError'))
    self.assertNotIn('read_a',server.toolset_runtime.published)
    r=client.post('/admin/toolsets',json={'action':'verify_upstream_tool','connection_id':'team','name':'read_a','fingerprint':'stale','arguments':{}});self.assertEqual(r.status_code,400)
    self.assertEqual(session.call_tool.await_count,1)

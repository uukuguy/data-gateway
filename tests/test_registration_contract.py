import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from data_gateway.service import Gateway
from data_gateway.server import create_server
from data_gateway.toolset_management import ToolsetManagement


def contract_read():
 return {'rows':[{'id':'synthetic-record'}]}


def document():
 return {'contract_version':1,'id':'contract_team','title':'契约数据工具','description':'提供方交付的完整契约','provider':'数据团队','version':'1.0',
  'metadata':{'provider_id':'team','owner':{'team':'数据维护组'},'data_sources':[{'id':'synthetic','name':'合成验证数据','type':'synthetic','origin':'synthetic'}]},
  'tools':[{'name':'contract_read','description':'查询数据','input_schema':{'type':'object','additionalProperties':False},'output_schema':{'type':'object'},
   'annotations':{'readOnlyHint':True,'destructiveHint':False,'openWorldHint':False},'environment_required':False,
   'execution':{'kind':'local','target':'test_registration_contract:contract_read'},'metadata':{'source_ids':['synthetic'],'limitations':['仅验证使用']}}]}


class RegistrationContractTests(unittest.TestCase):
 def test_import_complete_contract_and_query_metadata(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':[]}))
   gateway=Gateway.from_file(p);manager=ToolsetManagement(gateway,root/'state')
   runtime=manager.publish_contract(document())
   self.assertEqual(runtime.catalog()['toolsets'][0]['metadata']['owner']['team'],'数据维护组')
   self.assertIn('contract_read',ToolsetManagement(gateway,root/'state').runtime.published)

 def test_contract_file_load_exposes_metadata(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);(root/'team.json').write_text(json.dumps(document()))
   p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':['team.json']}))
   server=create_server(Gateway.from_file(p))
   async def check():
    response=await server.call_tool('describe_gateway_contract',{'tool_name':'contract_read'})
    self.assertEqual(response.structuredContent['data']['metadata']['source_ids'],['synthetic'])
    self.assertEqual(response.structuredContent['data']['toolset_metadata']['provider_id'],'team')
   asyncio.run(check())

 def test_unknown_source_reference_rejected(self):
  from data_gateway.registration_contract import validate_contract
  data=document();data['tools'][0]['metadata']['source_ids']=['unknown']
  with self.assertRaisesRegex(ValueError,'source'):validate_contract(data)

 def test_remote_environment_reference_is_checked_when_bound_to_instance(self):
  from data_gateway.registration_contract import validate_contract
  data=document();tool=data['tools'][0];tool['environment_required']=True
  tool['execution']={'kind':'mcp','target':'team/read','environment_ref':'instance'}
  data['connections']={'team':{'kind':'mcp','url':'http://127.0.0.1:18009/mcp','environment_id':'synthetic'}}
  validate_contract(data)

 def test_public_tool_output_requires_object_schema(self):
  from data_gateway.registration_contract import validate_contract
  data=document();data['tools'][0]['output_schema']={'type':'array'}
  with self.assertRaisesRegex(ValueError,'object'):validate_contract(data)

 def test_factory_can_return_plain_python_functions_without_mcp_objects(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);data=document();data['implementation']={'factory':'test_registration_contract:plain_factory'}
   (root/'team.json').write_text(json.dumps(data));p=root/'gateway.json';p.write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':['team.json']}))
   server=create_server(Gateway.from_file(p))
   from mcp.shared.memory import create_connected_server_and_client_session
   async def invoke():
    async with create_connected_server_and_client_session(server) as session:
     return await session.call_tool('contract_read',{})
   response=asyncio.run(invoke())
   self.assertEqual(response.structuredContent['rows'][0]['id'],'synthetic-record')


def plain_factory(context,contract):
 return {'test_registration_contract:contract_read':contract_read}

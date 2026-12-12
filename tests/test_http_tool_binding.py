import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from data_gateway.service import Gateway
from data_gateway.server import create_server

class HttpBindingTests(unittest.TestCase):
 def test_declared_api_operation_receives_json_only_and_result_is_validated(self):
  calls=[]
  async def handle(request):
   calls.append((str(request.url),json.loads(request.content),request.headers.get('authorization')))
   return httpx.Response(200,json={'rows':[{'id':'SYN-1'}]})
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   doc={'contract_version':1,'registration_id':'api.team','id':'api_tables','title':'API表服务','description':'独立API数据工具','provider':'数据方','version':'1',
    'connections':{'team':{'kind':'http','base_url':'http://team.test','environment_id':'synthetic','headers_env':{'Authorization':'API_EXAMPLE_AUTH'},'operations':{'read':{'method':'POST','path':'/tables/read'}}}},
    'tools':[{'name':'api_read','description':'查询','input_schema':{'type':'object','properties':{'id':{'type':'string'}},'required':['id']},'output_schema':{'type':'object','required':['rows']},'annotations':{'readOnlyHint':True,'destructiveHint':False,'openWorldHint':False},'execution':{'kind':'http','target':'team/read','environment_id':'synthetic'}}]}
   (root/'api.json').write_text(json.dumps(doc));(root/'gateway.json').write_text(json.dumps({'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':['api.json']}))
   original=httpx.AsyncClient
   def client(**options):return original(transport=httpx.MockTransport(handle),**options)
   server=create_server(Gateway.from_file(root/'gateway.json'))
   async def check():
    with patch.dict('os.environ',{'API_EXAMPLE_AUTH':'Bearer synthetic-api-credential'}):
     with patch('httpx.AsyncClient',side_effect=client):response=await server.call_tool('api_read',{'id':'SYN-1'})
    self.assertFalse(response.isError)
    self.assertEqual(response.structuredContent, {'rows': [{'id': 'SYN-1'}]})
    self.assertEqual(json.loads(response.content[0].text), response.structuredContent)
   asyncio.run(check())
   self.assertEqual(calls,[('http://team.test/tables/read',{'id':'SYN-1'},'Bearer synthetic-api-credential')])

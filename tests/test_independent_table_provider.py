import asyncio
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).parents[1]/'examples/table-data-provider/src'))
from table_data_provider.partition import NATIVE, TOOLSET
from table_data_provider.server import create_server

class IndependentProviderTests(unittest.TestCase):
 def test_provider_runs_without_gateway_bootstrap_or_registration(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'synthetic.db') as c:
    c.execute('CREATE TABLE SYN_SAMPLE(ID TEXT PRIMARY KEY, NAME TEXT)')
    c.execute("INSERT INTO SYN_SAMPLE VALUES ('SYN-1','合成记录')")
   p=root/'provider.json';p.write_text(json.dumps({'database':{'driver':'sqlite','source_id':'synthetic-team','origin':'synthetic','data_path':'synthetic.db','schemas':['main']}}))
   with patch('data_gateway.service.Gateway.from_file',side_effect=AssertionError('gateway bootstrapped')):
    server=create_server(p)
   async def check():
    self.assertEqual({tool.name for tool in await server.list_tools()},set(TOOLSET['tools'])|set(NATIVE['tools']))
    response=await server.call_tool('catalog_read_rows',{'table':'main.SYN_SAMPLE'})
    value=response.structuredContent if hasattr(response,'structuredContent') else response[1]
    self.assertEqual(value['data']['rows'][0]['ID'],'SYN-1')
   asyncio.run(check())

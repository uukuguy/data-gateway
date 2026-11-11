import asyncio
import importlib.util
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
from functools import partial
import unittest
import anyio
import uvicorn
from data_gateway.service import Gateway
from data_gateway.server import create_server
from table_data_provider.api import create_app
from table_data_provider.server import create_server as create_mcp

script=Path(__file__).parents[1]/'examples/table-data-provider/export_contract.py'
spec=importlib.util.spec_from_file_location('provider_contract_export',script);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class ProviderContractModeTests(unittest.TestCase):
 def test_same_contract_three_execution_modes_read_identical_database_records(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with sqlite3.connect(root/'synthetic.db') as c:
    c.execute('CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
    c.execute("INSERT INTO SYN_GRID VALUES ('SYN-1','合成电网')")
   database={'driver':'sqlite','source_id':'synthetic-team','data_path':str(root/'synthetic.db'),'schemas':['main'],'origin':'synthetic'}
   config=root/'provider.json';config.write_text(json.dumps({'database':database}))
   async def check():
    sockets=[];servers=[]
    try:
     for app in [create_mcp(config).streamable_http_app(),create_app(config)]:
      sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();sockets.append(sock)
      servers.append(uvicorn.Server(uvicorn.Config(app,log_level='error',timeout_graceful_shutdown=2)))
     async with anyio.create_task_group() as tasks:
      for server,sock in zip(servers,sockets):tasks.start_soon(partial(server.serve,sockets=[sock]))
      try:
       with anyio.fail_after(5):
        while not all(s.started for s in servers):await anyio.sleep(.01)
       observed=[]
       for execution in ['mcp','http','local']:
        url='http://127.0.0.1:'+str(sockets[0 if execution=='mcp' else 1].getsockname()[1])+('/mcp' if execution=='mcp' else '')
        doc=await module.export(config,url,'',execution)
        (root/(execution+'.json')).write_text(json.dumps(doc))
        settings={'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':[execution+'.json']}
        if execution=='local':
         from tests.binding_fixture import write_saved_binding
         write_saved_binding(root, database)
         settings.update(data_backend='database',database=database)
        path=root/(execution+'-gateway.json');path.write_text(json.dumps(settings));gateway=Gateway.from_file(path)
        from tests.binding_fixture import isolated_state
        with isolated_state(root, 'state-'+execution):
         server=create_server(gateway)
        response=await server.call_tool('catalog_read_rows',{'table':'main.SYN_GRID','filters':{'ID':'SYN-1'}})
        self.assertFalse(response.isError)
        observed.append(response.structuredContent['data']['rows'])
        if execution!='local':self.assertIsNone(gateway.database)
       self.assertEqual(observed,[[{'ID':'SYN-1','NAME':'合成电网'}]]*3)
      finally:
       for server in servers:server.should_exit=True
    finally:
     for sock in sockets:sock.close()
   anyio.run(check)

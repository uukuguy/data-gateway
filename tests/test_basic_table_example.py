import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from data_gateway.service import Gateway
from data_gateway.server import create_server


class BasicTableExampleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        with sqlite3.connect(self.root/'synthetic.db') as connection:
            connection.execute('CREATE TABLE SAMPLE_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
            connection.execute("INSERT INTO SAMPLE_GRID VALUES ('SYN-1','合成示例电网')")
        self.config = {'limits': {'cache_path': None}, 'data_backend': 'database', 'data_environment': 'synthetic',
            'database': {'driver':'sqlite','data_path':'synthetic.db','source_id':'synthetic-example','schemas':['main'],'origin':'synthetic'},
            'toolset_sources':['python:data_gateway.basic_table_toolset:load']}
        self.path=self.root/'gateway.json'
        self.path.write_text(json.dumps(self.config))
        from tests.binding_fixture import write_saved_binding
        write_saved_binding(self.root, self.config['database'])
        from unittest.mock import patch
        state=patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(self.root/'state')})
        state.start()
        self.addCleanup(state.stop)

    def test_native_registration_runs_real_table_discovery_and_query(self):
        server=create_server(Gateway.from_file(self.path))
        async def check():
            self.assertEqual(len(await server.list_tools()),8)
            response=await server.call_tool('list_source_tables',{})
            self.assertFalse(response.isError)
            response=await server.call_tool('describe_source_table',{'table':'main.SAMPLE_GRID'})
            self.assertFalse(response.isError)
            response=await server.call_tool('query_source_records',{'table':'main.SAMPLE_GRID','limit':1})
            self.assertEqual(response.structuredContent['data']['rows'][0]['ID'],'SYN-1')
        asyncio.run(check())

    def test_external_service_publishes_same_three_contracts(self):
        from data_gateway.basic_table_toolset import create_provider, manifest
        gateway=Gateway.from_file(self.path)
        provider=create_provider(gateway)
        async def check():
            tools=await provider.list_tools()
            self.assertEqual(len(tools),3)
            local={t.name:t for t in await create_server(gateway).list_tools()}
            for tool in tools:
                self.assertEqual(tool.inputSchema,local[tool.name].inputSchema)
                self.assertEqual(tool.outputSchema,local[tool.name].outputSchema)
            document=manifest(gateway,'table_provider')
            self.assertEqual(len(document['tools']),3)
            self.assertEqual(document['tools'][0]['execution']['kind'],'mcp')
        asyncio.run(check())

    def test_external_mcp_gateway_has_no_database_and_matches_native_rows(self):
        import socket
        from functools import partial
        import anyio
        import uvicorn
        from data_gateway.basic_table_toolset import create_provider, manifest
        source=Gateway.from_file(self.path)
        provider=create_provider(source)
        async def check():
            sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen()
            server=uvicorn.Server(uvicorn.Config(provider.streamable_http_app(),log_level='error',timeout_graceful_shutdown=2))
            try:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(partial(server.serve,sockets=[sock]))
                    try:
                        with anyio.fail_after(5):
                            while not server.started:await anyio.sleep(.01)
                        (self.root/'external-tools.json').write_text(json.dumps(manifest(source,'tables')))
                        config={'limits':{'cache_path':None},'data_environment':'synthetic','toolset_sources':['external-tools.json'],
                            'tool_connections':{'tables':{'kind':'mcp','environment_id':'synthetic','url':f'http://127.0.0.1:{sock.getsockname()[1]}/mcp'}}}
                        (self.root/'external.json').write_text(json.dumps(config))
                        remote_gateway=Gateway.from_file(self.root/'external.json')
                        self.assertIsNone(remote_gateway.database)
                        remote=create_server(remote_gateway)
                        native=create_server(source)
                        for name,args in [('list_source_tables',{}),('describe_source_table',{'table':'main.SAMPLE_GRID'}),
                                          ('query_source_records',{'table':'main.SAMPLE_GRID','limit':1})]:
                            a=await native.call_tool(name,args);b=await remote.call_tool(name,args)
                            self.assertFalse(b.isError,name)
                            self.assertEqual(a.structuredContent['data'],b.structuredContent['data'])
                    finally:server.should_exit=True
            finally:sock.close()
        anyio.run(check)

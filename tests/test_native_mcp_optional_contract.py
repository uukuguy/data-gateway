import unittest
from data_gateway.toolset_import import draft
from data_gateway.registration_contract import validate_contract

class NativeMcpOptionalContractTests(unittest.TestCase):
    def test_native_without_optional_metadata(self):
        doc = draft({'echo': {'inputSchema': {'type': 'object'}}}, connection_id='upstream', selections={'echo': 'echo'}, toolset_id='team', title='Team', description='Test', provider='Test', version='1', environment_id=None)
        self.assertIsNone(doc['tools'][0]['output_schema'])
        self.assertEqual(validate_contract(doc)['tools'][0]['annotations'], {})

    def test_real_http_mcp_round_trip_and_drift(self):
        import socket, tempfile, json
        from pathlib import Path
        from functools import partial
        from unittest.mock import patch
        import anyio, uvicorn
        from mcp.server.fastmcp import FastMCP
        from mcp.types import Tool, CallToolResult, TextContent
        from data_gateway.toolset_import import discover
        from data_gateway.server import create_server
        from data_gateway.service import Gateway
        from data_gateway.mcp_provider_connection import connect_mcp_provider
        from data_gateway.mcp_session_pool import POOL

        upstream = FastMCP('native', stateless_http=True, json_response=True)
        state = {'schema': None}
        @upstream._mcp_server.list_tools()
        async def list_native():
            return [Tool(name='native', inputSchema={'type':'object'}, outputSchema=state['schema'])]
        @upstream._mcp_server.call_tool(validate_input=False)
        async def call_native(name, arguments):
            return CallToolResult(content=[TextContent(type='text', text='first'), TextContent(type='text', text='second')], isError=arguments.get('error', False), structuredContent={'value': 'wrong'})
        async def run(root):
            sockets=[]; servers=[]
            def launch(app):
                sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();sockets.append(sock)
                server=uvicorn.Server(uvicorn.Config(app, log_level='error', timeout_graceful_shutdown=2));servers.append(server)
                return server, sock, sock.getsockname()[1]
            up, us, port = launch(upstream.streamable_http_app())
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(partial(up.serve, sockets=[us]))
                try:
                    with anyio.fail_after(5):
                        while not up.started: await anyio.sleep(.01)
                    connection={'kind':'mcp','url':f'http://127.0.0.1:{port}/mcp','environment_id':None}
                    discovered=await discover(connection)
                    doc=draft(discovered, connection_id='upstream', selections={'native':'native'},toolset_id='native',title='Native',description='Test',provider='Test',version='1',environment_id=None)
                    (root/'tools.json').write_text(json.dumps(doc))
                    (root/'gateway.json').write_text(json.dumps({'limits':{'cache_path':None},'toolset_sources':['tools.json'],'tool_connections':{'upstream':connection}}))
                    gateway=create_server(Gateway.from_file(root/'gateway.json'))
                    gw, gs, gp=launch(gateway.streamable_http_app());tasks.start_soon(partial(gw.serve,sockets=[gs]))
                    with anyio.fail_after(5):
                        while not gw.started: await anyio.sleep(.01)
                    async with connect_mcp_provider(f'http://127.0.0.1:{gp}/mcp') as client:
                        tool=next(t for t in (await client.session.list_tools()).tools if t.name=='native')
                        self.assertIsNone(tool.outputSchema)
                        self.assertEqual(tool.annotations.model_dump(exclude_none=True), {})
                        for error in (False, True):
                            result=await client.session.call_tool('native', {'error':error})
                            self.assertEqual([x.text for x in result.content], ['first','second'])
                            self.assertEqual(result.structuredContent, {'value':'wrong'})
                            self.assertEqual(result.isError, error)
                        state['schema']={'type':'object'}
                        result=await client.session.call_tool('native', {})
                        self.assertTrue(result.isError)
                        self.assertIn('contract changed', result.content[0].text)
                        state['schema']={'type':'object','properties':{'value':{'type':'integer'}},'required':['value']}
                        declared=await discover(connection)
                        checked=draft(declared, connection_id='upstream', selections={'native':'native'},toolset_id='native',title='Native',description='Test',provider='Test',version='1',environment_id=None)
                        (root/'tools.json').write_text(json.dumps(checked))
                        checked_gateway=create_server(Gateway.from_file(root/'gateway.json'))
                        with patch('data_gateway.mcp_session_pool.POOL.invoke', return_value=CallToolResult(content=[], structuredContent={'value':'wrong'})):
                            with self.assertRaisesRegex(Exception, 'output contract'):
                                await checked_gateway.call_tool('native', {})
                finally:
                    await POOL.aclose()
                    for server in servers: server.should_exit=True
            for sock in sockets: sock.close()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR':str(Path(tmp)/'state')}):
                anyio.run(run, Path(tmp))

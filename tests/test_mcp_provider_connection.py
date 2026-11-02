import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
import anyio
from data_gateway.mcp_provider_connection import connect_mcp_provider


class MCPProviderConnectionTests(unittest.TestCase):
    def test_no_ambient_gateway_credentials_and_cleanup_owned_by_context(self):
        observed={};closed=[]
        class Client:
            def __init__(self,**kwargs):observed.update(kwargs)
            async def __aenter__(self):return self
            async def __aexit__(self,*args):closed.append('http')
        class Session:
            def __init__(self,*args,**kwargs):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):closed.append('session')
            async def initialize(self):observed['initialized']=True
        @asynccontextmanager
        async def transport(*args,**kwargs):
            try:yield (None,None,None)
            finally:closed.append('transport')
        async def main():
            with patch.dict('os.environ',{'DATA_GATEWAY_TOKEN':'do-not-forward','HTTP_PROXY':'http://synthetic.invalid'}):
                with patch('data_gateway.mcp_provider_connection.httpx.AsyncClient',Client),patch('data_gateway.mcp_provider_connection.streamable_http_client',transport),patch('data_gateway.mcp_provider_connection.ClientSession',Session):
                    async with connect_mcp_provider('http://127.0.0.1:1/mcp'):
                        self.assertTrue(observed['initialized'])
                        self.assertEqual(observed['headers'],{})
                        self.assertFalse(observed['trust_env'])
                        self.assertFalse(observed['follow_redirects'])
                    self.assertEqual(closed,['session','transport','http'])
        anyio.run(main)

    def test_embedded_credentials_rejected_before_network(self):
        async def main():
            with self.assertRaises(ValueError):
                async with connect_mcp_provider('http://user:secret@synthetic.invalid/mcp'):pass
        anyio.run(main)

    def test_tool_list_change_and_close_invalidate_existing_bindings(self):
        from unittest.mock import AsyncMock
        from mcp import types
        from data_gateway.mcp_provider import MCPReadBinding,tool_schema_fingerprint
        from data_gateway.mcp_provider_connection import MCPProviderConnection
        from data_gateway.measurement import SourceError
        from data_gateway.contracts import result
        session=AsyncMock()
        tool=types.Tool(name='native',inputSchema={'type':'object'},annotations=types.ToolAnnotations(readOnlyHint=True))
        session.list_tools.return_value=types.ListToolsResult(tools=[tool])
        binding=MCPReadBinding('read','native',tool_schema_fingerprint(tool),dict,lambda r:result('ok'))
        async def main():
            connection=MCPProviderConnection(session)
            adapter=await connection.bind([binding])
            await connection.handle_message(types.ServerNotification(types.ToolListChangedNotification(method='notifications/tools/list_changed')))
            with self.assertRaises(SourceError) as error:await adapter.operations()['read']()
            self.assertEqual(error.exception.reason,'provider_binding_invalidated')
            session.call_tool.assert_not_called()
            replacement=await connection.bind([binding])
            connection.close()
            with self.assertRaises(SourceError):await replacement.operations()['read']()
            with self.assertRaises(SourceError):await connection.bind([binding])
        anyio.run(main)

    def test_real_mcp_tool_change_notification_invalidates_inflight_result(self):
        from unittest.mock import Mock
        from mcp import types
        from mcp.server.fastmcp import FastMCP,Context
        from mcp.shared.memory import create_connected_server_and_client_session
        from data_gateway.mcp_provider import MCPReadBinding,tool_schema_fingerprint
        from data_gateway.mcp_provider_connection import MCPProviderConnection
        from data_gateway.measurement import SourceError
        from data_gateway.contracts import result
        server=FastMCP('synthetic-changing-provider')
        @server.tool(annotations=types.ToolAnnotations(readOnlyHint=True))
        async def native(ctx:Context)->dict[str,str]:
            await ctx.session.send_tool_list_changed()
            return {'value':'synthetic'}
        mapper=Mock(return_value=result('ok'))
        async def main():
            owner=MCPProviderConnection()
            async with create_connected_server_and_client_session(server,message_handler=owner.handle_message) as session:
                owner.session=session
                tool=(await session.list_tools()).tools[0]
                adapter=await owner.bind([MCPReadBinding('read','native',tool_schema_fingerprint(tool),dict,mapper)])
                with self.assertRaises(SourceError) as error:await adapter.operations()['read']()
                self.assertEqual(error.exception.reason,'provider_binding_invalidated')
                mapper.assert_not_called()
            owner.close()
        anyio.run(main)

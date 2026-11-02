import unittest
from unittest.mock import AsyncMock
import anyio
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from data_gateway.contracts import result
from data_gateway.measurement import SourceError
from data_gateway.mcp_provider import MCPProviderAdapter, MCPReadBinding, tool_schema_fingerprint
from data_gateway.providers import ProviderDescriptor, ProviderRegistry


def convert(native):
    return result('ok',native.structuredContent)


class MCPProviderTests(unittest.TestCase):
    def test_real_mcp_session_binds_only_reviewed_native_operation(self):
        server=FastMCP('synthetic-team');calls=[]
        @server.tool(annotations=types.ToolAnnotations(readOnlyHint=True,destructiveHint=False))
        def native_load(code:str)->dict[str,str]:
            calls.append(code)
            return {'code':code,'origin':'synthetic'}
        async def main():
            async with create_connected_server_and_client_session(server) as session:
                tool=(await session.list_tools()).tools[0]
                binding=MCPReadBinding('load.query','native_load',tool_schema_fingerprint(tool),lambda a:{'code':a['object_id']},convert)
                adapter=await MCPProviderAdapter.bind(session,[binding])
                registry=ProviderRegistry()
                registry.register(ProviderDescriptor('team','Fixture','synthetic','mcp'),adapter.operations())
                response=await registry.execute_async('team','load.query',timeout=1,limiter=anyio.CapacityLimiter(1),object_id='SYN-1')
                self.assertEqual(response['status'],'ok')
                self.assertEqual(calls,['SYN-1'])
                self.assertEqual(response['provenance']['provider']['channel'],'mcp')
                self.assertEqual(response['provenance']['upstream']['tool'],'native_load')
                self.assertEqual(list(adapter.operations()),['load.query'])
        anyio.run(main)

    def test_schema_mismatch_and_unreviewed_write_fail_before_dispatch(self):
        tool=types.Tool(name='native',inputSchema={'type':'object'},annotations=types.ToolAnnotations(readOnlyHint=False))
        session=AsyncMock();session.list_tools.return_value=types.ListToolsResult(tools=[tool])
        async def main():
            with self.assertRaises(SourceError) as error:
                await MCPProviderAdapter.bind(session,[MCPReadBinding('read','native','wrong',dict,convert)])
            self.assertEqual(error.exception.reason,'provider_contract_mismatch')
            with self.assertRaises(SourceError) as error:
                await MCPProviderAdapter.bind(session,[MCPReadBinding('read','native',tool_schema_fingerprint(tool),dict,convert)])
            self.assertEqual(error.exception.reason,'provider_read_only_not_confirmed')
            session.call_tool.assert_not_called()
        anyio.run(main)

    def test_native_tool_error_is_not_data_gap_and_arguments_validated(self):
        tool=types.Tool(name='native',inputSchema={'type':'object','properties':{'code':{'type':'string'}},'required':['code']},annotations=types.ToolAnnotations(readOnlyHint=True))
        session=AsyncMock();session.list_tools.return_value=types.ListToolsResult(tools=[tool])
        session.call_tool.return_value=types.CallToolResult(isError=True,content=[types.TextContent(type='text',text='secret-native-error')])
        async def main():
            adapter=await MCPProviderAdapter.bind(session,[MCPReadBinding('read','native',tool_schema_fingerprint(tool),dict,convert)])
            with self.assertRaises(SourceError) as error:
                await adapter.operations()['read'](code=1)
            self.assertEqual(error.exception.reason,'provider_argument_contract_mismatch')
            session.call_tool.assert_not_called()
            response=await adapter.operations()['read'](code='SYN')
            self.assertEqual(response['status'],'error')
            self.assertEqual(response['gaps'][0]['reason'],'upstream_tool_error')
            self.assertNotIn('secret-native-error',str(response))
            adapter.invalidate()
            with self.assertRaises(SourceError) as error:
                await adapter.operations()['read'](code='SYN')
            self.assertEqual(error.exception.reason,'provider_binding_invalidated')
            self.assertEqual(session.call_tool.await_count,1)
        anyio.run(main)

    def test_metadata_timeout_and_cleanup_share_gateway_budget(self):
        from data_gateway.diagnostics import Diagnostics
        from pathlib import Path
        import tempfile
        tool=types.Tool(name='native',inputSchema={'type':'object'},annotations=types.ToolAnnotations(readOnlyHint=True))
        session=AsyncMock();session.list_tools.return_value=types.ListToolsResult(tools=[tool]);observed=[];closed=[]
        async def native(*args,**kwargs):
            observed.append(kwargs)
            try:await anyio.sleep(60)
            finally:closed.append(True)
        session.call_tool.side_effect=native
        async def main(sink):
            adapter=await MCPProviderAdapter.bind(session,[MCPReadBinding('read','native',tool_schema_fingerprint(tool),dict,convert)])
            registry=ProviderRegistry();registry.register(ProviderDescriptor('fake','Fixture','synthetic','mcp'),adapter.operations())
            with sink.call('query_source_records',{'task_id':'summer','run_id':'r1','trace_id':'trace-1'}) as trace:
                with self.assertRaises(SourceError) as error:
                    await registry.execute_async('fake','read',timeout=.03,limiter=anyio.CapacityLimiter(1))
                self.assertEqual(error.exception.reason,'query_timeout')
                sink.finish(trace,'error')
            meta=observed[0]['meta']['gateway/diagnostics']
            self.assertEqual(meta['task_id'],'summer');self.assertEqual(meta['run_id'],'r1')
            self.assertEqual(meta['trace_id'],'trace-1');self.assertTrue(meta['parent_span_id'])
            self.assertLessEqual(observed[0]['read_timeout_seconds'].total_seconds(),.03)
            self.assertEqual(closed,[True])
        with tempfile.TemporaryDirectory() as directory:
            sink=Diagnostics(Path(directory)/'calls.jsonl')
            try:anyio.run(main,sink)
            finally:sink.close()

    def test_disconnection_and_response_mapping_error_are_distinct(self):
        tool=types.Tool(name='native',inputSchema={'type':'object'},annotations=types.ToolAnnotations(readOnlyHint=True))
        session=AsyncMock();session.list_tools.return_value=types.ListToolsResult(tools=[tool])
        async def main():
            adapter=await MCPProviderAdapter.bind(session,[MCPReadBinding('read','native',tool_schema_fingerprint(tool),dict,lambda r:{'secret':'invalid-result'})])
            session.call_tool.side_effect=anyio.ClosedResourceError()
            with self.assertRaises(SourceError) as error:await adapter.operations()['read']()
            self.assertEqual(error.exception.reason,'source_connection_error')
            session.call_tool.side_effect=None;session.call_tool.return_value=types.CallToolResult(content=[])
            with self.assertRaises(SourceError) as error:await adapter.operations()['read']()
            self.assertEqual(error.exception.reason,'provider_response_contract_mismatch')
            self.assertNotIn('secret',str(error.exception))
        anyio.run(main)

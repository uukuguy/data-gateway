"""Loopback-only MCP integration with synthetic data and synthetic credentials."""
import socket
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from functools import partial
import anyio
import uvicorn
from pydantic import BaseModel
from mcp import types
from mcp.server.fastmcp import Context,FastMCP
from data_gateway.contracts import result
from data_gateway.diagnostics import Diagnostics
from data_gateway.mcp_provider import MCPProviderAdapter,MCPReadBinding,tool_schema_fingerprint
from data_gateway.mcp_provider_connection import connect_mcp_provider
from data_gateway.providers import ProviderDescriptor,ProviderRegistry


class NativeValue(BaseModel):
    code:str
    task_id:str
    received_provider_credentials:bool


class MCPProviderHTTPTests(unittest.TestCase):
    def test_loopback_http_reuses_session_and_forwards_only_explicit_credentials(self):
        calls=[]
        upstream=FastMCP('synthetic-upstream',stateless_http=True,json_response=True)
        @upstream.tool(annotations=types.ToolAnnotations(readOnlyHint=True))
        async def native_load(code:str,ctx:Context)->NativeValue:
            calls.append(code)
            meta=ctx.request_context.meta.model_dump() if ctx.request_context.meta else {}
            auth=ctx.request_context.request.headers.get('authorization')
            return NativeValue(code=code,task_id=meta.get('gateway/diagnostics',{}).get('task_id',''),received_provider_credentials=auth=='Bearer synthetic-team-token')
        async def main(sink):
            sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen();port=sock.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(upstream.streamable_http_app(),log_level='error',timeout_graceful_shutdown=2))
            try:
                async with anyio.create_task_group() as group:
                    group.start_soon(partial(server.serve,sockets=[sock]))
                    try:
                        with anyio.fail_after(5):
                            while not server.started:await anyio.sleep(.01)
                        with patch.dict('os.environ',{'DATA_GATEWAY_TOKEN':'never-forward-this-token'}):
                            async with connect_mcp_provider(f'http://127.0.0.1:{port}/mcp',headers={'Authorization':'Bearer synthetic-team-token'}) as connection:
                                tool=(await connection.session.list_tools()).tools[0]
                                adapter=await connection.bind([MCPReadBinding('read','native_load',tool_schema_fingerprint(tool),dict,lambda native:result('ok',native.structuredContent))])
                                registry=ProviderRegistry();registry.register(ProviderDescriptor('fixture','Fixture','synthetic','mcp'),adapter.operations())
                                for code in ['SYN-1','SYN-2']:
                                    with sink.call('query_source_records',{'task_id':'summer-http','run_id':'r1'}) as trace:
                                        response=await registry.execute_async('fixture','read',timeout=2,limiter=anyio.CapacityLimiter(1),code=code)
                                        sink.finish(trace,response['status'])
                                    self.assertEqual(response['data']['code'],code)
                                    self.assertEqual(response['data']['task_id'],'summer-http')
                                    self.assertTrue(response['data']['received_provider_credentials'])
                                self.assertEqual(calls,['SYN-1','SYN-2'])
                    finally:server.should_exit=True
            finally:sock.close()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'calls.jsonl';sink=Diagnostics(path)
            try:anyio.run(main,sink)
            finally:sink.close()
            log=path.read_text()
            self.assertNotIn('synthetic-team-token',log)
            self.assertNotIn('SYN-1',log)

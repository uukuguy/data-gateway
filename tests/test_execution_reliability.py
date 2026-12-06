import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch
import anyio
from mcp.types import Tool, CallToolResult
from mcp.server.fastmcp.exceptions import ToolError
from data_gateway.mcp_session_pool import MCPSessionPool
from data_gateway.toolset_runtime import invoke


class ReliabilityTests(unittest.TestCase):
    def test_unknown_upstream_outcome_is_not_replayed(self):
        async def run():
            calls = []
            native = Tool(name='write', inputSchema={'type': 'object'})
            class Session:
                async def list_tools(self, **kwargs):
                    return SimpleNamespace(tools=[native], nextCursor=None)
                async def call_tool(self, *args, **kwargs):
                    calls.append(args)
                    raise TimeoutError('response lost')
            @asynccontextmanager
            async def connect(*args, **kwargs):
                yield SimpleNamespace(session=Session())
            pool = MCPSessionPool()
            item = {'input_schema': {'type':'object'}, 'output_schema':None, 'annotations':{}}
            try:
                with patch('data_gateway.mcp_provider_connection.connect_mcp_provider', connect):
                    with self.assertRaisesRegex(ToolError, 'outcome is unknown'):
                        await pool.invoke('http://fake', {}, 1, item, 'write', {}, {})
            finally:
                await pool.aclose()
            self.assertEqual(len(calls), 1)
        asyncio.run(run())

    def test_expired_queued_call_does_not_execute(self):
        async def run():
            started, release = asyncio.Event(), asyncio.Event()
            calls = []
            @asynccontextmanager
            async def connect(*args, **kwargs): yield object()
            async def execute(owner, call, timeout, lane=None):
                calls.append(call.native_name)
                if call.native_name == 'first':
                    started.set()
                    await release.wait()
                return 'ok'
            pool = MCPSessionPool()
            with patch('data_gateway.mcp_provider_connection.connect_mcp_provider', connect), patch('data_gateway.mcp_session_pool._invoke', execute):
                first = asyncio.create_task(pool.invoke('http://fake', {}, 1, {}, 'first', {}, {}))
                await started.wait()
                try:
                    with anyio.fail_after(.02):
                        await pool.invoke('http://fake', {}, 1, {}, 'expired', {}, {})
                except TimeoutError: pass
                release.set()
                await first
                await pool.aclose()
            self.assertEqual(calls, ['first'])
        asyncio.run(run())

    def test_sync_deadline_does_not_return_success(self):
        async def run():
            with self.assertRaises(TimeoutError):
                with anyio.fail_after(.02):
                    await invoke(lambda: time.sleep(.08), {})
        asyncio.run(run())

    def test_async_adapter_with_shielded_worker_observes_deadline(self):
        async def handler():
            await anyio.to_thread.run_sync(lambda: time.sleep(.08))
            return 'late'
        async def run():
            with self.assertRaises(TimeoutError):
                with anyio.fail_after(.02):
                    await invoke(handler, {})
        asyncio.run(run())

"""Owned AnyIO session scopes must unwind in their original stack order."""
from contextlib import asynccontextmanager
import unittest
from unittest.mock import patch
import anyio


class SessionCleanupTests(unittest.TestCase):
    def test_pool_cleanup_tolerates_a_worker_cancelled_by_event_loop_shutdown(self):
        from data_gateway.mcp_session_pool import MCPSessionPool, _Lane
        pool = MCPSessionPool()
        async def leave_lane():
            lane = _Lane('http://127.0.0.1/mcp', {}, 2)
            pool._lanes[('test', (), 2)] = lane
            await anyio.sleep(0)
        anyio.run(leave_lane)
        anyio.run(pool.aclose)
        self.assertFalse(pool._lanes)

    def test_reconnect_and_shutdown_close_owned_session_scopes(self):
        from data_gateway.mcp_session_pool import _Lane
        async def run():
            counts = {'closed':0, 'calls':0}
            @asynccontextmanager
            async def connect(*args, **kwargs):
                async with anyio.create_task_group():
                    yield object()
                counts['closed'] += 1
            async def invoke(*args, lane):
                self.assertIsNotNone(lane)
                counts['calls'] += 1
                if counts['calls'] == 1:
                    raise anyio.ClosedResourceError()
                return 'ok'
            with patch('data_gateway.mcp_provider_connection.connect_mcp_provider', connect), \
                 patch('data_gateway.mcp_session_pool._invoke', invoke):
                lane = _Lane('http://127.0.0.1/mcp', {}, 2)
                try:
                    self.assertEqual(await lane.request(None, 'echo', {}, {}), 'ok')
                finally:
                    await lane.close()
            self.assertEqual(counts['closed'], 2)
        anyio.run(run)

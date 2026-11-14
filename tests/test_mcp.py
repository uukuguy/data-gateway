import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_client_discovers_and_calls_contracts(self):
        self.assertTrue((ROOT / 'src/data_gateway/server.py').exists(), 'MCP server not implemented')
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'points.json').write_text(json.dumps([{'time': '2024-07-01T00:00:00+08:00', 'value': 12, 'valid': True}]))
            (root / 'gateway.json').write_text(json.dumps({'datasets': [{'id': 'load', 'object_name': '测试网', 'indicator': '负荷', 'unit': 'MW',
                         'backend': 'local', 'path': 'points.json', 'semantics_confirmed': True, 'origin': 'synthetic', 'step_minutes': 15}], 'toolset_sources':['python:data_gateway.grid_toolsets:load'] + [str(ROOT / 'src/data_gateway/assets/toolsets/examples' / (name+'.json')) for name in ('catalog','series','snapshot')]}))
            params = StdioServerParameters(command=sys.executable,
                args=['-m', 'data_gateway', '--config', str(root / 'gateway.json'), '--transport', 'stdio'],
                env={'PYTHONPATH': str(ROOT / 'src')})
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    listing = await session.list_tools()
                    names = {t.name for t in listing.tools}
                    for required in ('find_operation_data', 'get_operation_statistics', 'get_operation_series',
                                     'get_network_snapshot', 'resolve_region_scope', 'discover_gateway'):
                        self.assertIn(required, names)
                    for absent in ('execute_readonly_sql', 'search_data_catalog', 'query_object_series', 'list_source_tables'):
                        self.assertNotIn(absent, names)
                    scope = await session.call_tool('resolve_region_scope', {'scope': '南三区'})
                    self.assertEqual([x['name'] for x in scope.structuredContent['data']['members']], ['华东', '华中', '西南'])
                    for tool in listing.tools:
                        self.assertIsNotNone(tool.outputSchema)
                    found = await session.call_tool('find_operation_data', {'query': '负荷'})
                    self.assertFalse(found.isError)
                    self.assertEqual(found.structuredContent['data'][0]['data_ref'], 'load')
                    stats = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'load',
                        'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00', 'statistics': ['max']}]})
                    self.assertEqual(stats.structuredContent['status'], 'ok')
                    self.assertEqual(stats.structuredContent['data'][0]['result']['data']['max']['value'], 12)
                    cached = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'load',
                        'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00', 'statistics': ['max']}]})
                    cached_result = cached.structuredContent['data'][0]['result']
                    self.assertTrue(cached_result['provenance']['served_from_cache'])
                    self.assertTrue(cached_result['calculation']['cache']['hit'])
                    self.assertEqual(cached_result['calculation']['cache']['ttl_seconds'], 31536000)
                    changed = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'load',
                        'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00',
                        'statistics': ['above_days'], 'threshold': 10, 'resolution': 'day'}]})
                    changed_result = changed.structuredContent['data'][0]['result']
                    self.assertTrue(changed_result['calculation']['cache']['hit'])
                    self.assertEqual(changed_result['calculation']['cache']['granularity'], 'month')
                    self.assertEqual(changed_result['data']['summary']['above_days'], 1)
                    extended = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'load',
                        'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:30:00+08:00',
                        'statistics': ['count']}]})
                    extended_result = extended.structuredContent['data'][0]['result']
                    self.assertTrue(extended_result['provenance']['served_from_cache'])
                    self.assertFalse(extended_result['calculation']['cache']['hit'])
                    self.assertEqual(extended_result['calculation']['cache']['status'], 'partial_hit')
                    self.assertEqual(extended_result['calculation']['cache']['months'][0]['fetched_intervals'], 1)

                    fresh = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'load',
                        'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00', 'statistics': ['max']}],
                        'cache_mode': 'refresh'})
                    self.assertFalse(fresh.structuredContent['data'][0]['result']['provenance']['served_from_cache'])
                    batch = await session.call_tool('get_operation_statistics', {'queries': [
                        {'data_ref': 'load', 'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00',
                         'resolution': 'day', 'statistics': ['min', 'max', 'count']},
                        {'data_ref': 'not_mapped', 'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00'}],
                        'cache_mode': 'refresh'})
                    self.assertFalse(batch.isError)
                    self.assertEqual(batch.structuredContent['status'], 'partial')
                    self.assertEqual(batch.structuredContent['data'][0]['result']['data']['summary']['max']['value'], 12)
                    absent = await session.call_tool('get_network_snapshot', {'object_name': '测试网', 'at_time': '2024-07-01T00:00:00+08:00'})
                    self.assertFalse(absent.isError)
                    self.assertEqual(absent.structuredContent['status'], 'unavailable')
                    invalid = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'load', 'start_time': 'bad', 'end_time': 'bad'}]})
                    self.assertTrue(invalid.isError)
                    (root / 'points.json').write_text('bad')
                    failed = await session.call_tool('get_operation_series', {'data_ref': 'load',
                        'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T00:15:00+08:00'})
                    self.assertTrue(failed.isError)
                    self.assertEqual(failed.structuredContent['status'], 'error')

    async def test_streamable_http_and_token(self):
        import asyncio
        import socket
        import subprocess
        import httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        with tempfile.TemporaryFile(mode='w+') as log:
            process = subprocess.Popen([sys.executable, '-m', 'data_gateway', '--config', str(ROOT / 'examples/synthetic/gateway.json'),
                '--transport', 'streamable-http', '--port', str(port)],
                env={**os.environ, 'PYTHONPATH': str(ROOT / 'src'), 'DATA_GATEWAY_TOKEN': 'test-token'}, stdout=log, stderr=log)
            try:
                async with httpx.AsyncClient(trust_env=False) as client:
                    deadline = asyncio.get_running_loop().time() + 30
                    while asyncio.get_running_loop().time() < deadline:
                        try:
                            ready = await client.get(f'http://127.0.0.1:{port}/health')
                            if ready.status_code == 200:
                                break
                        except httpx.ConnectError:
                            pass
                        if process.poll() is not None:
                            log.seek(0)
                            self.fail(log.read())
                        await asyncio.sleep(0.1)
                    else:
                        log.seek(0)
                        self.fail('HTTP server did not become healthy: ' + log.read())
                    denied = await client.post(f'http://127.0.0.1:{port}/mcp', json={})
                    self.assertEqual(denied.status_code, 401)
                async with httpx.AsyncClient(headers={'Authorization': 'Bearer test-token'}, trust_env=False) as mcp_http:
                    async with streamable_http_client(f'http://127.0.0.1:{port}/mcp', http_client=mcp_http) as (reader, writer, _):
                        async with ClientSession(reader, writer) as session:
                            await session.initialize()
                            stats = await session.call_tool('get_operation_statistics', {'queries': [{'data_ref': 'demo.load',
                                'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-03T00:00:00+08:00', 'statistics': ['max', 'count']}]})
                            self.assertFalse(stats.isError)
                            self.assertEqual(stats.structuredContent['data'][0]['result']['data']['count'], 192)
                            self.assertEqual(stats.structuredContent['data'][0]['result']['data']['max']['value'], 119)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()

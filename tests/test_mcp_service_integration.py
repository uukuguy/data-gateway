import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP

from data_gateway.server import BearerMiddleware, create_server
from data_gateway.service import Gateway


class RunningServer:
    def __init__(self, app, sock):
        self.sock = sock
        self.server = uvicorn.Server(uvicorn.Config(app, log_level='error', timeout_graceful_shutdown=2))
        self.thread = threading.Thread(target=self.server.run, kwargs={'sockets': [sock]}, daemon=True)
    def start(self):
        self.thread.start()
        for _ in range(500):
            if self.server.started:
                return
            time.sleep(.01)
        raise RuntimeError('server failed to start')
    def close(self):
        if not self.thread.is_alive():
            return
        self.server.should_exit = True
        self.thread.join(5)
        self.sock.close()
        if self.thread.is_alive():
            raise RuntimeError('server failed to stop')


def listener():
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.listen()
    return sock


class ServiceIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_http_mcp(self):
        seen = []
        native = FastMCP('independent', json_response=False, stateless_http=False)
        @native.tool()
        def echo(value: str) -> str:
            return 'echo:' + value
        @native.resource('fixture://hello')
        def hello() -> str:
            return 'resource-value'
        @native.prompt()
        def greet(name: str) -> str:
            return 'hello ' + name
        upstream_app = BearerMiddleware(native.streamable_http_app(), 'upstream-token')
        async def record(scope, receive, send):
            if scope['type'] == 'http':
                seen.append(dict(scope['headers']).get(b'authorization'))
            await upstream_app(scope, receive, send)
        upstream_socket = listener()
        upstream = RunningServer(record, upstream_socket)
        upstream.start()
        self.addCleanup(upstream.close)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'gateway.json'
            config.write_text(json.dumps({'limits': {'cache_path': None}, 'data_backend': 'database',
                'database': {'driver': 'sqlite', 'data_path': 'empty.db', 'source_id': 'empty', 'schemas': ['main']},
                'toolset_sources': []}))
            gateway_socket = listener()
            port = gateway_socket.getsockname()[1]
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(root / 'state')}):
                server = create_server(Gateway.from_file(config), port=port)
            grants = {'scoped': {'providers': ['unrelated']}, 'service-reader': {'mcp_services': ['sample']}}
            gateway = RunningServer(BearerMiddleware(server.streamable_http_app(), 'reader', 'manager', grants=grants), gateway_socket)
            gateway.start()
            self.addCleanup(gateway.close)
            base = f'http://127.0.0.1:{port}'
            async with httpx.AsyncClient(base_url=base, trust_env=False) as http:
                payload = {'action': 'register', 'service_id': 'sample', 'name': 'Sample',
                           'url': f'http://127.0.0.1:{upstream_socket.getsockname()[1]}/mcp', 'authorization': 'Bearer upstream-token'}
                result = await http.post('/admin/mcp-services', headers={'Authorization': 'Bearer manager'}, json=payload)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertNotIn('upstream-token', result.text)
                second = await http.post('/admin/mcp-services', headers={'Authorization': 'Bearer manager'}, json={**payload, 'service_id': 'other'})
                self.assertEqual(second.status_code, 200, second.text)
                self.assertEqual((await http.get('/mcp/services/other', headers={'Authorization': 'Bearer service-reader'})).status_code, 403)
                self.assertEqual((await http.post('/admin/mcp-services', headers={'Authorization': 'Bearer reader'}, json={'action':'list'})).status_code, 401)
                self.assertEqual((await http.get('/mcp/services/sample')).status_code, 401)
                self.assertEqual((await http.get('/mcp/services/sample', headers={'Authorization':'Bearer scoped'})).status_code, 403)
                self.assertEqual((await http.get('/mcp/services/sample', headers={'Authorization':'Bearer reader', 'Host':'evil.example'})).status_code, 421)
                async def session(token, path, callback):
                    async with httpx.AsyncClient(headers={'Authorization': f'Bearer {token}'}, timeout=10, trust_env=False) as client:
                        async with streamable_http_client(base + path, http_client=client) as (read, write, _):
                            async with ClientSession(read, write) as s:
                                await s.initialize()
                                await callback(s)
                async def gateway_check(s):
                    tools = await s.list_tools()
                    self.assertEqual(len(tools.tools), 5)
                    result = await s.call_tool('discover_gateway', {})
                    self.assertEqual({item['service_id'] for item in result.structuredContent['data']['mcp_services']}, {'sample', 'other'})
                    resource = await s.read_resource('gateway://mcp-services')
                    self.assertEqual({item['service_id'] for item in json.loads(resource.contents[0].text)['services']}, {'sample', 'other'})
                await session('reader', '/mcp', gateway_check)
                async def scoped_check(s):
                    result = await s.call_tool('discover_gateway', {})
                    self.assertEqual(result.structuredContent['data']['mcp_services'], [])
                await session('scoped', '/mcp', scoped_check)
                async def upstream_check(s):
                    self.assertEqual([t.name for t in (await s.list_tools()).tools], ['echo'])
                    result = await s.call_tool('echo', {'value':'abc'})
                    self.assertEqual(result.content[0].text, 'echo:abc')
                    self.assertEqual((await s.read_resource('fixture://hello')).contents[0].text, 'resource-value')
                    self.assertEqual((await s.get_prompt('greet', {'name':'Ada'})).messages[0].content.text, 'hello Ada')
                await session('service-reader', '/mcp/services/sample', upstream_check)
                self.assertTrue(seen)
                self.assertEqual(set(seen), {b'Bearer upstream-token'})
                result = await http.post('/admin/mcp-services', headers={'Authorization':'Bearer manager'}, json={'action':'set_enabled', 'service_id':'sample', 'enabled':False})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual((await http.get('/mcp/services/sample', headers={'Authorization':'Bearer reader'})).status_code, 404)
                result = await http.post('/admin/mcp-services', headers={'Authorization':'Bearer manager'}, json={'action':'remove', 'service_id':'sample'})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual((await http.get('/mcp/services/sample', headers={'Authorization':'Bearer reader'})).status_code, 404)
            gateway.close()

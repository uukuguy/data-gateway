import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from data_gateway.mcp_services import Registry, probe


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        async def inspect(url, headers):
            return {'capabilities': {}, 'counts': {'tools': 1}, 'contract_revision': 'abc'}
        self.registry = Registry(Path(self.tmp.name) / 'private', inspect)

    async def register(self):
        return await self.registry.manage({'action': 'register', 'service_id': 'one', 'name': 'One', 'url': 'http://localhost/mcp', 'authorization': 'secret'})

    async def test_private_restart_and_lifecycle(self):
        result = await self.register()
        self.assertNotIn('secret', json.dumps(result))
        self.assertNotIn('localhost', json.dumps(result))
        self.assertEqual(self.registry.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.registry.path.stat().st_mode & 0o777, 0o600)
        restarted = Registry(self.registry.root)
        self.assertEqual(restarted.resolve('one')['headers']['Authorization'], 'secret')
        self.assertEqual(restarted.list_public([]), [])
        self.assertEqual(restarted.list_public()[0]['route'], '/mcp/services/one')
        await self.registry.manage({'action': 'set_enabled', 'service_id': 'one', 'enabled': False})
        with self.assertRaises(KeyError): restarted.resolve('one')
        self.assertEqual(restarted.list_public(), [])
        self.assertEqual(len((await restarted.manage({'action': 'list'}))['services']), 1)
        await self.registry.manage({'action': 'remove', 'service_id': 'one'})
        self.assertEqual((await restarted.manage({'action': 'list'}))['services'], [])

    async def test_refresh_failure_retains_revision_and_redacts(self):
        await self.register()
        old = self.registry.resolve('one')['revision']
        async def bad(*args): raise RuntimeError('secret')
        self.registry.probe = bad
        result = await self.registry.manage({'action': 'refresh', 'service_id': 'one'})
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual(self.registry.resolve('one')['revision'], old)
        self.assertEqual(self.registry.list_public()[0]['status'], 'unreachable')
        self.assertEqual(self.registry.list_public()[0]['contract_revision'], 'abc')

    async def test_refresh_revision_tracks_contract(self):
        await self.register()
        original = self.registry.resolve('one')['revision']
        await self.registry.manage({'action': 'refresh', 'service_id': 'one'})
        self.assertEqual(self.registry.resolve('one')['revision'], original)
        async def changed(*args):
            return {'capabilities': {}, 'counts': {'resource_templates': 1}, 'contract_revision': 'template-changed'}
        self.registry.probe = changed
        await self.registry.manage({'action': 'refresh', 'service_id': 'one'})
        self.assertNotEqual(self.registry.resolve('one')['revision'], original)

    async def test_reject_invalid_ids_urls_and_headers(self):
        for fields in ({'service_id': '../escape'}, {'url': 'http://user:secret@localhost/mcp'}, {'url': 'http://localhost/mcp#secret'}, {'headers': {'Host': 'evil'}}, {'headers': {'X-Test': 'bad\r\nInjected: yes'}}):
            payload = {'action': 'register', 'service_id': 'one', 'name': 'One', 'url': 'http://localhost/mcp'}
            payload.update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                await self.registry.manage(payload)

    async def test_real_probe(self):
        app = FastMCP('test-service', stateless_http=True, json_response=True)
        @app.tool()
        def hello(name: str) -> str: return name
        @app.resource('test://item')
        def item() -> str: return 'item'
        @app.resource('test://items/{item_id}')
        def template(item_id: str) -> str: return item_id
        @app.prompt()
        def greeting(name: str) -> str: return name
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        server = uvicorn.Server(uvicorn.Config(app.streamable_http_app(), log_level='error'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            for _ in range(100):
                if server.started: break
                await asyncio.sleep(.01)
            result = await probe(f'http://127.0.0.1:{sock.getsockname()[1]}/mcp', {})
            self.assertEqual(result['counts'], {'tools': 1, 'resources': 1, 'resource_templates': 1, 'prompts': 1})
            self.assertEqual(len(result['contract_revision']), 64)
        finally:
            server.should_exit = True
            await task
            sock.close()

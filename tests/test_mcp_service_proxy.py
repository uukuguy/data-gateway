import asyncio
import unittest

import httpx

from data_gateway.mcp_service_proxy import MCPServiceProxy


class Registry:
    revision = 1
    enabled = True

    def revision_guard(self, service_id, revision):
        return lambda: self.enabled and self.revision == revision

    def resolve(self, service_id):
        return {'url': 'http://upstream/mcp', 'headers': {'X-Secret': 'server'},
                'revision': self.revision, 'enabled': self.enabled}


async def fallback(scope, receive, send):
    raise AssertionError('unexpected fallback')


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.seen = []
        self.registry = Registry()
        def upstream(request):
            self.seen.append(request)
            return httpx.Response(200, headers={'mcp-session-id': 'upstream-secret',
                                               'content-type': 'application/json'}, content=b'{"jsonrpc":"2.0"}')
        self.upstream = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        self.app = MCPServiceProxy(fallback, self.registry, lambda scope, service_id: True, client=self.upstream)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://gateway')

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.upstream.aclose()

    async def test_sessions_headers_revision_delete_and_raw_posts(self):
        auth = {'Authorization': 'Bearer one'}
        first = await self.client.post('/mcp/services/a', headers={**auth, 'Cookie': 'private'}, content=b'{}')
        session = first.headers['mcp-session-id']
        self.assertNotEqual(session, 'upstream-secret')
        self.assertNotIn('authorization', self.seen[0].headers)
        self.assertNotIn('cookie', self.seen[0].headers)
        self.assertEqual(self.seen[0].headers['x-secret'], 'server')
        headers = {**auth, 'Mcp-Session-Id': session}
        for body in (b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
                     b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":2}}'):
            self.assertEqual((await self.client.post('/mcp/services/a', headers=headers, content=body)).status_code, 200)
            self.assertEqual(self.seen[-1].content, body)
            self.assertEqual(self.seen[-1].headers['mcp-session-id'], 'upstream-secret')
        self.assertEqual((await self.client.get('/mcp/services/b', headers=headers)).status_code, 404)
        self.assertEqual((await self.client.get('/mcp/services/a', headers={**headers, 'Authorization': 'Bearer two'})).status_code, 404)
        self.registry.revision = 2
        self.assertEqual((await self.client.get('/mcp/services/a', headers=headers)).status_code, 404)
        self.registry.revision = 1
        first = await self.client.post('/mcp/services/a', headers=auth, content=b'{}')
        session = first.headers['mcp-session-id']
        headers = {**auth, 'Mcp-Session-Id': session}
        self.registry.enabled = False
        self.assertEqual((await self.client.get('/mcp/services/a', headers=headers)).status_code, 404)
        self.registry.enabled = True
        self.assertEqual((await self.client.get('/mcp/services/a', headers=headers)).status_code, 404)
        first = await self.client.post('/mcp/services/a', headers=auth, content=b'{}')
        headers['Mcp-Session-Id'] = first.headers['mcp-session-id']
        self.assertEqual((await self.client.delete('/mcp/services/a', headers=headers)).status_code, 200)
        self.assertEqual((await self.client.get('/mcp/services/a', headers=headers)).status_code, 404)

    async def test_error_and_body_limit(self):
        def failure(request):
            raise httpx.ConnectError('server secret http://internal', request=request)
        async with httpx.AsyncClient(transport=httpx.MockTransport(failure)) as upstream:
            app = MCPServiceProxy(fallback, self.registry, lambda scope, service_id: True, client=upstream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://gateway') as client:
                result = await client.post('/mcp/services/a', content=b'{}')
                self.assertEqual(result.status_code, 502)
                self.assertNotIn('secret', result.text)
                self.assertNotIn('internal', result.text)
                self.assertEqual((await client.post('/mcp/services/a', content=b'x' * (2 * 1024 * 1024 + 1))).status_code, 413)

    async def test_sse_stream_and_disconnect_closes_upstream(self):
        closed = asyncio.Event()
        allow_second = asyncio.Event()
        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: first\n\n'
                await allow_second.wait()
                yield b'data: second\n\n'
                await asyncio.Event().wait()
            async def aclose(self):
                closed.set()
        async def upstream(request):
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=Stream())
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            app = MCPServiceProxy(fallback, self.registry, lambda scope, service_id: True, client=client)
            events = asyncio.Queue()
            sent = asyncio.Queue()
            await events.put({'type': 'http.request', 'body': b'', 'more_body': False})
            async def receive():
                return await events.get()
            async def send(event):
                await sent.put(event)
            scope = {'type': 'http', 'path': '/mcp/services/a', 'method': 'GET', 'headers': [], 'query_string': b''}
            task = asyncio.create_task(app(scope, receive, send))
            self.assertEqual((await asyncio.wait_for(sent.get(), 1))['status'], 200)
            self.assertEqual((await asyncio.wait_for(sent.get(), 1))['body'], b'data: first\n\n')
            allow_second.set()
            self.assertEqual((await asyncio.wait_for(sent.get(), 1))['body'], b'data: second\n\n')
            await events.put({'type': 'http.disconnect'})
            await asyncio.wait_for(task, 1)
            self.assertTrue(closed.is_set())

    async def test_disconnect_before_response_headers(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()
        async def upstream(request):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            app = MCPServiceProxy(fallback, self.registry, lambda scope, service_id: True, client=client)
            events = asyncio.Queue()
            await events.put({'type': 'http.request', 'body': b'', 'more_body': False})
            sent = []
            async def receive():
                return await events.get()
            async def send(event):
                sent.append(event)
            scope = {'type': 'http', 'path': '/mcp/services/a', 'method': 'GET', 'headers': [], 'query_string': b''}
            task = asyncio.create_task(app(scope, receive, send))
            await asyncio.wait_for(started.wait(), 1)
            await events.put({'type': 'http.disconnect'})
            await asyncio.wait_for(task, 1)
            self.assertTrue(cancelled.is_set())
            self.assertEqual(sent, [])

    async def test_missing_and_disabled_registry_raise_key_error(self):
        first = await self.client.post('/mcp/services/a', headers={'Authorization': 'Bearer one'})
        session = first.headers['mcp-session-id']
        def missing(service_id):
            raise KeyError(service_id)
        self.registry.resolve = missing
        result = await self.client.get('/mcp/services/a', headers={'Authorization': 'Bearer one', 'Mcp-Session-Id': session})
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result.text, 'Service not found')
        self.assertNotIn(session, self.app.sessions)

    async def test_nonmatching_paths_fall_back(self):
        calls = []
        async def other(scope, receive, send):
            calls.append(scope['path'])
            await send({'type': 'http.response.start', 'status': 404, 'headers': []})
            await send({'type': 'http.response.body', 'body': b''})
        app = MCPServiceProxy(other, self.registry, lambda scope, service_id: True, client=self.upstream)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://gateway') as client:
            for path in ('/mcp/services/', '/mcp/services/a/extra', '/mcp/services'):
                self.assertEqual((await client.get(path)).status_code, 404)
        self.assertEqual(len(calls), 3)

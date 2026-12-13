"""Native HTTP transport for independently registered MCP services."""
import asyncio
import hashlib
import secrets
import time
from collections import OrderedDict

import httpx

from .provider_access import grant_still_valid


class MCPServiceProxy:
    def __init__(self, app, registry, authorize, *, client=None, session_ttl=3600, max_sessions=4096):
        self.app, self.registry, self.authorize = app, registry, authorize
        self.client = client
        self.session_ttl, self.max_sessions = session_ttl, max_sessions
        self.sessions = OrderedDict()

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        prefix = '/mcp/services/'
        if scope['type'] != 'http' or not path.startswith(prefix) or not path[len(prefix):] or '/' in path[len(prefix):]:
            return await self.app(scope, receive, send)
        service_id = path[len(prefix):]

        async def error(status, message):
            await send({'type': 'http.response.start', 'status': status, 'headers': [(b'content-type', b'text/plain; charset=utf-8')]})
            await send({'type': 'http.response.body', 'body': message.encode()})

        if scope.get('query_string'):
            return await error(400, 'Query strings are not supported')
        if scope['method'] not in ('POST', 'GET', 'DELETE'):
            return await error(405, 'Method not allowed')
        if not grant_still_valid() or not self.authorize(scope, service_id):
            return await error(403, 'Forbidden')
        try:
            service = self.registry.resolve(service_id)
        except KeyError:
            service = None
        if not service or not service.get('enabled', True):
            for key, entry in list(self.sessions.items()):
                if entry[0] == service_id:
                    del self.sessions[key]
            return await error(404, 'Service not found')
        headers = [(k.lower(), v) for k, v in scope.get('headers', [])]
        credential = b'\0'.join(v for k, v in headers if k == b'authorization')
        fingerprint = hashlib.sha256(credential).digest()
        revision = service['revision']
        current_service = self.registry.revision_guard(service_id, revision)
        now = time.monotonic()
        for key, value in list(self.sessions.items()):
            if now - value[4] > self.session_ttl:
                del self.sessions[key]
        session = next((v.decode('latin1') for k, v in headers if k == b'mcp-session-id'), None)
        upstream_session = None
        if session:
            entry = self.sessions.get(session)
            if not entry or entry[:3] != (service_id, revision, fingerprint):
                if entry and entry[0] == service_id and entry[1] != revision:
                    del self.sessions[session]
                return await error(404, 'Session not found')
            upstream_session = entry[3]
            self.sessions[session] = (*entry[:4], now)
            self.sessions.move_to_end(session)
        def rejection():
            if not grant_still_valid() or not self.authorize(scope, service_id):
                denied = (403, 'Forbidden')
            elif not current_service():
                denied = (404, 'Service not found')
            else:
                return None
            if session:
                self.sessions.pop(session, None)
            return denied

        body = bytearray()
        while True:
            event = await receive()
            if event['type'] == 'http.disconnect':
                return
            body.extend(event.get('body', b''))
            if len(body) > 2 * 1024 * 1024:
                return await error(413, 'Request body too large')
            if not event.get('more_body', False):
                break
        if denied := rejection():
            return await error(*denied)
        allowed = {b'accept', b'content-type', b'mcp-protocol-version', b'last-event-id'}
        outgoing = [(k.decode('latin1'), v.decode('latin1')) for k, v in headers if k in allowed]
        outgoing.extend(service.get('headers', {}).items())
        if upstream_session:
            outgoing.append(('Mcp-Session-Id', upstream_session))
        client = self.client or httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(30, read=None), trust_env=False)
        response = None
        send_task = None
        disconnect_task = None

        async def disconnect():
            while (await receive())['type'] != 'http.disconnect':
                pass

        try:
            request = client.build_request(scope['method'], service['url'], headers=outgoing, content=bytes(body), timeout=httpx.Timeout(30, read=None))
            async def dispatch():
                nonlocal response
                if denied := rejection():
                    return denied
                response = await client.send(request, stream=True, follow_redirects=False)
                return None

            disconnect_task = asyncio.create_task(disconnect())
            send_task = asyncio.create_task(dispatch())
            done, _ = await asyncio.wait((send_task, disconnect_task), return_when=asyncio.FIRST_COMPLETED)
            if disconnect_task in done:
                return
            if denied := await send_task:
                return await error(*denied)
            if denied := rejection():
                return await error(*denied)
            response_headers = []
            forbidden = {b'connection', b'keep-alive', b'proxy-authenticate', b'proxy-authorization', b'te', b'trailer', b'transfer-encoding', b'upgrade', b'location', b'set-cookie', b'mcp-session-id'}
            # A scoped stream can end early. Let ASGI frame the bytes actually sent.
            forbidden.add(b'content-length')
            for value in response.headers.get_list('connection'):
                forbidden.update(part.strip().lower().encode('latin1') for part in value.split(','))
            for k, v in response.headers.raw:
                if k.lower() not in forbidden:
                    response_headers.append((k.lower(), v))
            upstream_id = response.headers.get('mcp-session-id')
            if upstream_id and 200 <= response.status_code < 300:
                if not session:
                    session = secrets.token_urlsafe(32)
                self.sessions[session] = (service_id, revision, fingerprint, upstream_id, now)
                self.sessions.move_to_end(session)
                while len(self.sessions) > self.max_sessions:
                    self.sessions.popitem(last=False)
                response_headers.append((b'mcp-session-id', session.encode()))
            if scope['method'] == 'DELETE' and session and 200 <= response.status_code < 300:
                self.sessions.pop(session, None)
            await send({'type': 'http.response.start', 'status': response.status_code, 'headers': response_headers})
            async def stream():
                # Response headers are already committed. Stop delivery without
                # adding an error payload to the upstream protocol stream.
                if response.is_stream_consumed:
                    if not rejection():
                        await send({'type': 'http.response.body', 'body': response.content, 'more_body': True})
                else:
                    async for chunk in response.aiter_raw():
                        if rejection():
                            break
                        await send({'type': 'http.response.body', 'body': chunk, 'more_body': True})
                await send({'type': 'http.response.body', 'body': b'', 'more_body': False})

            stream_task = asyncio.create_task(stream())
            try:
                done, _ = await asyncio.wait((stream_task, disconnect_task), return_when=asyncio.FIRST_COMPLETED)
                if stream_task in done:
                    await stream_task
            finally:
                for task in (stream_task, disconnect_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(stream_task, disconnect_task, return_exceptions=True)
        except httpx.HTTPError:
            if response is None:
                await error(502, 'Upstream service unavailable')
        finally:
            for task in (send_task, disconnect_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(*(task for task in (send_task, disconnect_task) if task is not None), return_exceptions=True)
            if response is not None:
                await response.aclose()
            if self.client is None:
                await client.aclose()

"""Owned external MCP sessions with explicit credentials, never gateway tokens."""
from contextlib import asynccontextmanager
from datetime import timedelta
import math
from urllib.parse import urlsplit
import anyio
import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from .execution_budget import remaining_timeout


class MCPProviderConnection:
    """Own binding validity for one MCP session; never silently rebind."""
    def __init__(self, session=None, message_handler=None):
        self.session = session
        self._adapters = []
        self._generation = 0
        self._closed = False
        self._message_handler = message_handler

    def invalidate(self):
        self._generation += 1
        for adapter in self._adapters:
            adapter.invalidate()
        self._adapters.clear()

    def close(self):
        self._closed = True
        self.invalidate()

    async def handle_message(self, message):
        if isinstance(message, Exception) or (isinstance(message,types.ServerNotification) and isinstance(message.root,types.ToolListChangedNotification)):
            self.invalidate()
        if self._message_handler:
            await self._message_handler(message)

    async def bind(self, bindings, *, timeout=30):
        from .mcp_provider import MCPProviderAdapter
        from .measurement import SourceError
        if self._closed:
            raise SourceError('provider_binding_invalidated','MCP connection has closed')
        generation = self._generation
        adapter = await MCPProviderAdapter.bind(self.session,bindings,timeout=timeout)
        if self._closed or self._generation != generation:
            adapter.invalidate()
            raise SourceError('provider_binding_invalidated','Native tools changed while binding; review again')
        self._adapters.append(adapter)
        return adapter


@asynccontextmanager
async def connect_mcp_provider(url, *, headers=None, timeout=30, message_handler=None):
    endpoint = urlsplit(url)
    if endpoint.scheme not in {'http','https'} or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.fragment:
        raise ValueError('An explicit HTTP(S) MCP endpoint without embedded credentials is required')
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Positive finite session timeout required')
    # No DATA_GATEWAY_TOKEN, environment proxies, or ambient credentials.
    async with httpx.AsyncClient(headers=dict(headers or {}),trust_env=False,timeout=remaining_timeout(timeout),follow_redirects=False) as client:
        async with streamable_http_client(url,http_client=client) as (reader,writer,_):
            owner = MCPProviderConnection(message_handler=message_handler)
            async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=timeout),message_handler=owner.handle_message) as session:
                owner.session = session
                try:
                    with anyio.fail_after(remaining_timeout(timeout)):
                        initialized = await session.initialize()
                    info = getattr(initialized, 'serverInfo', None)
                    owner.server_info = {'name': getattr(info, 'name', '') or '',
                                         'version': getattr(info, 'version', '') or '',
                                         'instructions': getattr(initialized, 'instructions', None) or ''}
                    yield owner
                finally:
                    owner.close()

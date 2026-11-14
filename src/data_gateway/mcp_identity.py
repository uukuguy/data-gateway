"""Publish a server display title with SDKs that omit Implementation.title."""
from mcp.types import JSONRPCResponse


class _TitleStream:
    def __init__(self, stream, title):
        self.stream = stream
        self.title = title

    async def send(self, message):
        response = message.message.root
        if isinstance(response, JSONRPCResponse):
            result = response.result
            # Only initialization results contain both fields.
            if 'protocolVersion' in result and 'serverInfo' in result:
                result['serverInfo']['title'] = self.title
        await self.stream.send(message)

    def __getattr__(self, name):
        return getattr(self.stream, name)

    async def __aenter__(self):
        await self.stream.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self.stream.__aexit__(*args)


def attach_server_title(server, title):
    """Adapt outgoing initialization for HTTP, SSE and stdio alike."""
    original_run = server.run

    async def run(read_stream, write_stream, *args, **kwargs):
        return await original_run(read_stream, _TitleStream(write_stream, title), *args, **kwargs)

    server.run = run

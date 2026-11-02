"""Only synthetic loopback services; no production source or credentials."""
import asyncio
import json
from pathlib import Path
import socket
import tempfile
import unittest
from functools import partial
from unittest.mock import patch

import anyio
import uvicorn
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.toolset_import import discover, draft


async def bus_adapter(operation, arguments, connection):
    assert operation == 'lookup'
    return {'value': arguments['value']}


class EchoValue(BaseModel):
    value: str


class RegisteredTransportTests(unittest.TestCase):
    def server(self, root, manifest, connection):
        (root / 'tools.json').write_text(json.dumps(manifest))
        (root / 'gateway.json').write_text(json.dumps({
            'limits': {'cache_path': None}, 'toolset_sources': ['tools.json'],
            'data_environment': 'synthetic', 'tool_connections': {'upstream': connection}}))
        return create_server(Gateway.from_file(root / 'gateway.json'))

    def test_service_bus_registered_adapter(self):
        native = {'lookup': {'inputSchema': {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': ['value']},
                             'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}, 'outputSchema': EchoValue.model_json_schema()}}
        manifest = draft(native, connection_id='upstream', selections={'lookup': 'bus_echo'}, toolset_id='bus', title='总线测试',
                         description='合成总线回显', provider='测试', version='1', environment_id='synthetic')
        manifest['tools'][0]['execution']['kind'] = 'service_bus'
        with tempfile.TemporaryDirectory() as directory:
            server = self.server(Path(directory), manifest, {'kind': 'service_bus', 'environment_id': 'synthetic',
                'adapter': 'test_registered_transports:bus_adapter'})
            response = asyncio.run(server.call_tool('bus_echo', {'value': 'test'}))
            self.assertEqual(response.structuredContent, {'value': 'test'})

    def test_mcp_discovery_draft_registration_and_call(self):
        native = FastMCP('synthetic-provider', stateless_http=True, json_response=True)
        @native.tool(annotations={'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False})
        async def echo(value: str) -> EchoValue:
            return EchoValue(value=value)
        async def run(root):
            sock = socket.socket()
            sock.bind(('127.0.0.1', 0))
            sock.listen()
            port = sock.getsockname()[1]
            upstream = uvicorn.Server(uvicorn.Config(native.streamable_http_app(), log_level='error', timeout_graceful_shutdown=2))
            try:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(partial(upstream.serve, sockets=[sock]))
                    try:
                        with anyio.fail_after(5):
                            while not upstream.started:
                                await anyio.sleep(.01)
                        connection = {'kind': 'mcp', 'url': f'http://127.0.0.1:{port}/mcp', 'environment_id': 'synthetic', 'timeout_seconds': 5}
                        discovered = await discover(connection)
                        manifest = draft(discovered, connection_id='upstream', selections={'echo': 'team_echo'}, toolset_id='team',
                                         title='外部团队', description='合成回显', provider='测试', version='1', environment_id='synthetic')
                        server = self.server(root, manifest, connection)
                        response = await server.call_tool('team_echo', {'value': 'over-http'})
                        self.assertEqual(response.structuredContent, {'value': 'over-http'})
                        # A changed native schema must not silently bypass review.
                        manifest['tools'][0]['output_schema']['description'] = 'changed'
                        changed = self.server(root, manifest, connection)
                        with self.assertRaisesRegex(Exception, 'contract changed'):
                            await changed.call_tool('team_echo', {'value': 'blocked'})
                    finally:
                        from data_gateway.mcp_session_pool import POOL
                        await POOL.aclose()
                        upstream.should_exit = True
            finally:
                sock.close()
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(Path(directory) / 'state')}):
                anyio.run(run, Path(directory))

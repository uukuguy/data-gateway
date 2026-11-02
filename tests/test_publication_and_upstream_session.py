"""Multi-process publication and upstream MCP session reuse. Synthetic loopback only."""
from contextlib import asynccontextmanager
from copy import deepcopy
from functools import partial
import json
from multiprocessing import Process
from pathlib import Path
import socket
import tempfile
import traceback
import unittest

import anyio
import uvicorn
from mcp import ClientSession
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

from data_gateway.mcp_session_pool import POOL
from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.toolset_import import discover, draft
from data_gateway.toolset_management import ToolsetManagement
from test_registration_contract import document


def _publish(root, registration_id, tool_name):
    try:
        doc = document()
        doc['registration_id'] = registration_id
        doc['id'] = tool_name
        doc['tools'][0]['name'] = tool_name
        doc['tools'][0]['id'] = tool_name
        doc['tools'][0]['execution']['target'] = 'data_gateway.contracts:result'
        gateway = Gateway.from_file(Path(root) / 'gateway.json')
        ToolsetManagement(gateway, Path(root) / 'state').publish_contract(doc)
    except Exception:
        traceback.print_exc()
        raise


class PublicationConsistencyTests(unittest.TestCase):
    def test_two_processes_keep_both_registrations_and_stale_preview_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'gateway.json').write_text(json.dumps({'limits': {'cache_path': None}, 'toolset_sources': []}))
            processes = [
                Process(target=_publish, args=(str(root), 'team.one', 'read_one')),
                Process(target=_publish, args=(str(root), 'team.two', 'read_two')),
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(30)
            self.assertEqual([process.exitcode for process in processes], [0, 0])
            gateway = Gateway.from_file(root / 'gateway.json')
            manager = ToolsetManagement(gateway, root / 'state')
            self.assertEqual(set(manager.runtime.published), {'read_one', 'read_two'})
            stale = manager.generation
            other = document()
            other['registration_id'] = 'team.three'
            other['id'] = 'read_three'
            other['tools'][0]['name'] = 'read_three'
            other['tools'][0]['id'] = 'read_three'
            other['tools'][0]['execution']['target'] = 'data_gateway.contracts:result'
            fresh = ToolsetManagement(gateway, root / 'state')
            fresh.publish_contract(deepcopy(other))
            with self.assertRaisesRegex(ValueError, 'preview again'):
                manager.publish_contract(document(), expected_generation=stale)
            reloaded = ToolsetManagement(gateway, root / 'state')
            self.assertIn('read_three', reloaded.runtime.published)
            self.assertIn('read_one', reloaded.runtime.published)


class EchoValue(BaseModel):
    value: str


class UpstreamSessionTests(unittest.TestCase):
    def test_session_is_reused_reconnects_once_and_still_rejects_contract_changes(self):
        native = FastMCP('synthetic-provider', stateless_http=True, json_response=True)

        @native.tool(annotations={'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False})
        async def echo(value: str) -> EchoValue:
            return EchoValue(value=value)

        async def run(root):
            from data_gateway import mcp_provider_connection as connection_module
            opens = {'count': 0}
            real_connect = connection_module.connect_mcp_provider
            real_call = ClientSession.call_tool
            state = {'fail_next': False, 'failures_left': 0}

            @asynccontextmanager
            async def counting(*args, **kwargs):
                opens['count'] += 1
                async with real_connect(*args, **kwargs) as owner:
                    yield owner

            async def flaky(self, name, arguments=None, **kwargs):
                if state['fail_next']:
                    state['fail_next'] = False
                    raise anyio.ClosedResourceError()
                if state['failures_left']:
                    state['failures_left'] -= 1
                    raise anyio.ClosedResourceError()
                return await real_call(self, name, arguments, **kwargs)

            connection_module.connect_mcp_provider = counting
            # The pool imports the function directly, so patch both names.
            import data_gateway.mcp_session_pool as pool_module
            pool_module.connect_mcp_provider = counting
            ClientSession.call_tool = flaky
            sock = socket.socket()
            sock.bind(('127.0.0.1', 0))
            sock.listen()
            port = sock.getsockname()[1]
            upstream = uvicorn.Server(uvicorn.Config(native.streamable_http_app(), log_level='error', timeout_graceful_shutdown=2))
            try:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(partial(upstream.serve, sockets=[sock]))
                    try:
                        with anyio.fail_after(8):
                            while not upstream.started:
                                await anyio.sleep(0.01)
                        connection = {'kind': 'mcp', 'url': f'http://127.0.0.1:{port}/mcp', 'environment_id': 'synthetic', 'timeout_seconds': 5}
                        discovered = await discover(connection)
                        manifest = draft(discovered, connection_id='upstream', selections={'echo': 'team_echo'}, toolset_id='team',
                                         title='外部团队', description='合成回显', provider='测试', version='1', environment_id='synthetic')
                        (root / 'tools.json').write_text(json.dumps(manifest))
                        (root / 'gateway.json').write_text(json.dumps({
                            'limits': {'cache_path': None}, 'toolset_sources': ['tools.json'],
                            'data_environment': 'synthetic', 'tool_connections': {'upstream': connection}}))
                        server = create_server(Gateway.from_file(root / 'gateway.json'))

                        async def call():
                            response = await server.call_tool('team_echo', {'value': 'reused'})
                            self.assertEqual(response.structuredContent, {'value': 'reused'})

                        async with anyio.create_task_group() as calls:
                            calls.start_soon(call)
                            calls.start_soon(call)
                        self.assertEqual(opens['count'], 1)
                        state['fail_next'] = True
                        await call()
                        self.assertEqual(opens['count'], 2)
                        manifest['tools'][0]['output_schema']['description'] = 'changed'
                        (root / 'tools.json').write_text(json.dumps(manifest))
                        changed = create_server(Gateway.from_file(root / 'gateway.json'))
                        with self.assertRaisesRegex(Exception, 'contract changed'):
                            await changed.call_tool('team_echo', {'value': 'blocked'})
                        self.assertEqual(opens['count'], 2)
                        state['failures_left'] = 2
                        with self.assertRaisesRegex(Exception, 'after one reconnect'):
                            await call()
                        self.assertEqual(opens['count'], 3)
                    finally:
                        await POOL.aclose()
                        upstream.should_exit = True
            finally:
                connection_module.connect_mcp_provider = real_connect
                pool_module.connect_mcp_provider = real_connect
                ClientSession.call_tool = real_call
                sock.close()

        with tempfile.TemporaryDirectory() as directory:
            anyio.run(run, Path(directory))

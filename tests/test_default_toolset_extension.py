import json
from functools import partial
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest

import anyio
import uvicorn

from data_gateway.default_installation import DIRECTORY, includes_defaults
from data_gateway.default_toolset_endpoint import create_http, create_mcp
from data_gateway.service import Gateway
from data_gateway.toolset_externalize import contract_identity, extension_contract, installed_contract
from data_gateway.toolset_management import ToolsetManagement
from data_gateway.toolset_runtime import ToolsetRuntime


def business(payload):
    return {'status': payload['status'], 'total': payload['data']['total'],
            'tables': [item['table_ref'] for item in payload['data']['tables']]}


class DefaultToolsetExtensionTests(unittest.TestCase):
    def test_structured_query_schema_matches_all_installed_copies(self):
        expected = json.loads((DIRECTORY.parents[1] / 'contracts/structured-query.json').read_text())
        self.assertIn('join_key_check', expected['properties'])
        checked = []
        for path in sorted(DIRECTORY.glob('*.json')):
            schemas = json.loads(path.read_text()).get('schemas', {})
            if 'structured-query' in schemas:
                with self.subTest(toolset=path.name):
                    self.assertEqual(schemas['structured-query'], expected)
                checked.append(path.name)
        self.assertIn('structured_query.json', checked)

    def test_every_installed_toolset_keeps_one_contract_across_three_bindings(self):
        paths = sorted(DIRECTORY.glob('*.json'))
        self.assertEqual(len(paths), 23)
        for path in paths:
            source = installed_contract(path.stem)
            for execution in ('local', 'mcp', 'http'):
                converted = extension_contract(
                    source, execution, url='http://127.0.0.1:9' + ('/mcp' if execution == 'mcp' else ''),
                    environment_id=None if execution == 'local' else 'synthetic')
                self.assertEqual(contract_identity(source), contract_identity(converted))
                self.assertEqual({tool['execution']['kind'] for tool in converted['tools']}, {execution})

    def test_installed_toolset_publishes_as_local_mcp_and_http_with_the_same_result(self):
        source = installed_contract('table_access')
        contracts = {
            'local': extension_contract(source, 'local'),
            'mcp': extension_contract(source, 'mcp', url='http://127.0.0.1:9/mcp', environment_id='synthetic'),
            'http': extension_contract(source, 'http', url='http://127.0.0.1:9', environment_id='synthetic'),
        }
        self.assertEqual(contract_identity(source), contract_identity(contracts['local']))
        self.assertEqual(contract_identity(source), contract_identity(contracts['mcp']))
        self.assertEqual(contract_identity(source), contract_identity(contracts['http']))
        self.assertEqual({tool['execution']['kind'] for tool in contracts['mcp']['tools']}, {'mcp'})
        self.assertEqual({tool['execution']['kind'] for tool in contracts['http']['tools']}, {'http'})

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with sqlite3.connect(root / 'synthetic.db') as connection:
                connection.execute('CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
                connection.execute("INSERT INTO SYN_GRID VALUES ('SYN-1', '合成电网')")
            database = {'driver': 'sqlite', 'origin': 'synthetic', 'source_id': 'extension-fixture',
                        'data_path': 'synthetic.db', 'schemas': ['main']}
            provider_config = root / 'provider.json'
            provider_config.write_text(json.dumps({
                'limits': {'cache_path': None}, 'data_environment': 'synthetic', 'data_backend': 'database',
                'database': database, 'toolset_sources': [str(DIRECTORY / 'table_access.json')],
            }))
            reference = ToolsetRuntime(Gateway.from_file(provider_config))
            expected = business(anyio.run(reference.call, 'search_data_catalog', {'query': 'SYN'}).structuredContent)
            self.assertEqual(expected['status'], 'ok')

            changed = json.loads(json.dumps(contracts['local']))
            changed['tools'][0]['annotations']['readOnlyHint'] = False
            rejected = root / 'gateway-rejected.json'
            rejected.write_text(json.dumps({'limits': {'cache_path': None}, 'data_environment': 'synthetic',
                                            'data_backend': 'database', 'database': database, 'toolset_sources': []}))
            with self.assertRaisesRegex(ValueError, 'does not match registered contract'):
                ToolsetManagement(Gateway.from_file(rejected), root / 'rejected-state').publish_contract(changed)

            sockets = []
            servers = []
            try:
                for app in (create_mcp(provider_config).streamable_http_app(), create_http(provider_config)):
                    sock = socket.socket()
                    sock.bind(('127.0.0.1', 0))
                    sock.listen()
                    sockets.append(sock)
                    servers.append(uvicorn.Server(uvicorn.Config(app, log_level='error', timeout_graceful_shutdown=2)))

                async def check():
                    async with anyio.create_task_group() as tasks:
                        for server, sock in zip(servers, sockets):
                            tasks.start_soon(partial(server.serve, sockets=[sock]))
                        try:
                            with anyio.fail_after(8):
                                while not all(server.started for server in servers):
                                    await anyio.sleep(0.01)
                            observed = []
                            for execution, sock, suffix in (
                                ('mcp', sockets[0], '/mcp'),
                                ('http', sockets[1], ''),
                                ('local', None, ''),
                            ):
                                port = sockets[0 if execution == 'mcp' else 1].getsockname()[1]
                                url = 'http://127.0.0.1:' + str(port) + suffix
                                document = contracts['local'] if execution == 'local' else extension_contract(
                                    source, execution, url=url, environment_id='synthetic')
                                path = root / f'{execution}.json'
                                path.write_text(json.dumps(document))
                                self.assertFalse(includes_defaults([str(path)]))
                                settings = {'limits': {'cache_path': None}, 'data_environment': 'synthetic', 'toolset_sources': []}
                                if execution == 'local':
                                    settings.update(data_backend='database', database=database)
                                config = root / f'{execution}-gateway.json'
                                config.write_text(json.dumps(settings))
                                manager = ToolsetManagement(Gateway.from_file(config), root / f'{execution}-state')
                                self.assertNotIn('search_data_catalog', manager.runtime.published)
                                manager.publish_contract(document)
                                self.assertIn('search_data_catalog', manager.runtime.published)
                                self.assertEqual(manager.runtime.tools['search_data_catalog'].registration_id, 'default.table_access')
                                if execution != 'local':
                                    self.assertIsNone(manager.gateway.database)
                                response = await manager.runtime.call('search_data_catalog', {'query': 'SYN'})
                                self.assertFalse(response.isError)
                                observed.append(business(response.structuredContent))
                                if execution == 'local':
                                    with self.assertRaisesRegex(ValueError, '不能单独开通或停用'):
                                        manager.set_activation(enabled=False, toolset_id='table_access')
                                    self.assertIn('search_data_catalog', manager.runtime.published)
                            self.assertEqual(observed, [expected, expected, expected])
                        finally:
                            for server in servers:
                                server.should_exit = True

                anyio.run(check)
            finally:
                for sock in sockets:
                    sock.close()

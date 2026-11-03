import json
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'examples' / 'table-data-provider' / 'src'))

import anyio
import uvicorn
from data_gateway.contracts import result
from data_gateway.external_mcp import install_external_mcp
from data_gateway.instance_context import InstanceContext
from data_gateway.mcp_provider import MCPReadBinding, tool_schema_fingerprint
from data_gateway.measurement import SourceError
from data_gateway.server import create_server, main
from table_data_provider.authentication import Authentication
from table_data_provider.binding import REVIEWED_FINGERPRINT, bindings
from table_data_provider.server import create_server as create_provider


def bad_bindings():
    return [MCPReadBinding('records.query', 'native_records', '0' * 64, lambda arguments: {'code': arguments['table']}, lambda native: result('ok', {'rows': []}))]


class ExternalMCPInstallTests(unittest.TestCase):
    def test_reviewed_fingerprint_matches_the_native_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._database(root)
            server = create_provider(root / 'provider.json')
            async def check():
                tool = next(tool for tool in await server.list_tools() if tool.name == 'native_records')
                self.assertEqual(tool_schema_fingerprint(tool), REVIEWED_FINGERPRINT)
                self.assertEqual(bindings()[0].schema_fingerprint, REVIEWED_FINGERPRINT)
                self.assertTrue(tool.annotations.readOnlyHint)
            anyio.run(check)

    def test_gateway_startup_binds_native_records_without_a_local_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._database(root)
            token = 'table-provider-token'
            port = self._serve(root / 'provider.json', token)
            try:
                config = self._gateway(root, port)
                with patch.dict('os.environ', {'TABLE_MCP_AUTH': 'Bearer ' + token, 'DATA_GATEWAY_STATE_DIR': str(root / 'state')}):
                    gateway = InstanceContext.from_file(config)
                    async def check():
                        async with install_external_mcp(gateway):
                            from data_gateway.default_toolsets.facade import provider_context
                            facade = provider_context(gateway)
                            self.assertIsNone(facade.database)
                            self.assertEqual(facade.record_provider_id, 'table-data-provider')
                            server = create_server(gateway)
                            names = {tool.name for tool in await server.list_tools()}
                            self.assertIn('query_source_records', names)
                            self.assertNotIn('native_records', names)
                            response = await server.call_tool('query_source_records', {'table': 'main.SYN_GRID', 'limit': 1})
                            self.assertFalse(response.isError, response)
                            body = response.structuredContent
                            self.assertEqual(body['status'], 'ok')
                            self.assertEqual(body['data']['rows'], [{'ID': 'SYN-1', 'NAME': '合成电网'}])
                            self.assertEqual(body['provenance']['provider']['provider_id'], 'table-data-provider')
                            self.assertEqual(body['provenance']['upstream']['tool'], 'native_records')
                            self.assertEqual(body['provenance']['upstream']['schema_fingerprint'], REVIEWED_FINGERPRINT)
                            matched = await server.call_tool('query_source_records', {'table': 'main.SYN_GRID', 'filters': {'ID': 'SYN-1'}, 'limit': 5})
                            self.assertFalse(matched.isError, matched)
                            self.assertEqual(matched.structuredContent['data']['rows'], [{'ID': 'SYN-1', 'NAME': '合成电网'}])
                            empty = await server.call_tool('query_source_records', {'table': 'main.SYN_GRID', 'filters': {'ID': {'op': 'eq', 'value': 'MISSING'}}, 'limit': 5})
                            self.assertFalse(empty.isError, empty)
                            self.assertEqual(empty.structuredContent['status'], 'ok')
                            self.assertEqual(empty.structuredContent['data']['rows'], [])
                            for arguments in ({'table': 'main.SYN_GRID', 'query': '合成'}, {'table': 'main.SYN_GRID', 'order_by': ['ID']}):
                                refused = await server.call_tool('query_source_records', arguments)
                                self.assertTrue(refused.isError, refused)
                                reasons = [item.get('reason') for item in refused.structuredContent['gaps']]
                                self.assertEqual(reasons, ['provider_argument_contract_mismatch'])
                    anyio.run(check)
                    main(['--config', str(config), '--export-schema', str(root / 'tools.json')])
                exported = {tool['name'] for tool in json.loads((root / 'tools.json').read_text())}
                self.assertIn('query_source_records', exported)
                self.assertNotIn('native_records', exported)
            finally:
                self.provider.should_exit = True
                self.thread.join(timeout=5)
                self.sock.close()

    def test_stale_fingerprint_and_missing_credential_do_not_bind(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._database(root)
            token = 'table-provider-token'
            port = self._serve(root / 'provider.json', token)
            try:
                config = self._gateway(root, port, adapter='tests.test_external_mcp_install:bad_bindings')
                gateway = InstanceContext.from_file(config)
                with patch.dict('os.environ', {'TABLE_MCP_AUTH': 'Bearer ' + token}):
                    with self.assertRaises(SourceError) as caught:
                        anyio.run(self._install, gateway)
                    self.assertEqual(caught.exception.reason, 'provider_contract_mismatch')
                bare = InstanceContext.from_file(self._gateway(root, port))
                with self.assertRaises(ValueError):
                    anyio.run(self._install, bare)
            finally:
                self.provider.should_exit = True
                self.thread.join(timeout=5)
                self.sock.close()

    def test_external_binding_does_not_replace_a_database_record_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / 'gateway.db'
            with sqlite3.connect(database) as connection:
                connection.execute('CREATE TABLE SAMPLE(ID TEXT PRIMARY KEY)')
            config = {'limits': {'cache_path': None}, 'data_backend': 'database', 'data_environment': 'synthetic',
                      'database': {'driver': 'sqlite', 'data_path': 'gateway.db', 'source_id': 'local', 'schemas': ['main'], 'origin': 'synthetic'},
                      'external_mcp': [self._provider(9)]}
            path = root / 'gateway.json'
            path.write_text(json.dumps(config))
            gateway = InstanceContext.from_file(path)
            with self.assertRaisesRegex(ValueError, 'already bound'):
                anyio.run(self._install, gateway)

    @staticmethod
    async def _install(gateway):
        async with install_external_mcp(gateway):
            return

    def _database(self, root):
        with sqlite3.connect(root / 'synthetic.db') as connection:
            connection.execute('CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
            connection.execute("INSERT INTO SYN_GRID VALUES ('SYN-1','合成电网')")
        (root / 'provider.json').write_text(json.dumps({'database': {
            'driver': 'sqlite', 'source_id': 'synthetic-team', 'origin': 'synthetic', 'data_path': 'synthetic.db', 'schemas': ['main']}}))

    def _serve(self, config, token):
        app = Authentication(create_provider(config).streamable_http_app(), token)
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen()
        self.provider = uvicorn.Server(uvicorn.Config(app, log_level='error', timeout_graceful_shutdown=2))
        async def serve():
            await self.provider.serve(sockets=[self.sock])
        self.thread = threading.Thread(target=lambda: anyio.run(serve), daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.provider.started:
                return self.sock.getsockname()[1]
            time.sleep(0.05)
        self.fail('table provider did not start')

    def _provider(self, port, adapter='table_data_provider.binding:bindings'):
        return {'provider_id': 'table-data-provider', 'label': '数据表服务', 'endpoint': f'http://127.0.0.1:{port}/mcp',
                'headers_env': {'Authorization': 'TABLE_MCP_AUTH'}, 'timeout_seconds': 30,
                'source_id': 'table-data-provider', 'adapter': adapter, 'origin': 'synthetic'}

    def _gateway(self, root, port, adapter='table_data_provider.binding:bindings'):
        path = root / 'gateway.json'
        path.write_text(json.dumps({'limits': {'cache_path': None}, 'data_environment': 'synthetic', 'external_mcp': [self._provider(port, adapter)]}))
        return path

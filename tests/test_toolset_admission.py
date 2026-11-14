import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'examples/table-data-provider/src'))
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import anyio
import uvicorn
from starlette.testclient import TestClient

from data_gateway.server import create_server
from data_gateway.service import Gateway
from data_gateway.toolset_import import contracts_from_discovery, connection_identity
from table_data_provider.authentication import Authentication
from table_data_provider.server import create_server as create_provider


def native(name):
    return {'name': name, 'description': name, 'inputSchema': {'type': 'object'}, 'outputSchema': {'type': 'object'},
            'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}


def discovered(tools, descriptor=None):
    return {'tools': tools, 'server': {'name': '示例服务', 'version': '1', 'instructions': '先看说明。'}, 'descriptor': descriptor}


class PartitionTests(unittest.TestCase):
    def test_address_without_descriptor_imports_one_toolset(self):
        tools = {'alpha': native('alpha'), 'beta': native('beta')}
        document = contracts_from_discovery(discovered(tools), connection_id='mcp_127.0.0.1_9_mcp',
            connection={'kind': 'mcp', 'url': 'http://127.0.0.1:9/mcp', 'environment_id': 'synthetic', 'headers_env': {'Authorization': 'TABLE_MCP_AUTH'}},
            environment_id='synthetic')
        self.assertEqual(document['registration_id'], 'mcp:mcp_127.0.0.1_9_mcp')
        self.assertEqual([tool['name'] for tool in document['tools']], ['alpha', 'beta'])
        self.assertNotIn('TABLE_MCP_AUTH_VALUE', json.dumps(document))
        self.assertEqual(connection_identity('http://127.0.0.1:9/mcp'), 'mcp_127.0.0.1_9_mcp')

    def test_missing_or_incomplete_partition_still_imports_the_whole_service(self):
        tools = {'alpha': native('alpha'), 'beta': native('beta')}
        connection = {'kind': 'mcp', 'url': 'http://127.0.0.1:9/mcp', 'environment_id': 'synthetic', 'headers_env': {}}
        partial_descriptor = {'contract_version': 1, 'provider': '数据团队', 'version': '1',
                              'toolsets': [{'id': 'only', 'title': '部分', 'description': '未覆盖全部工具', 'tools': ['alpha']}]}
        document = contracts_from_discovery(discovered(tools, partial_descriptor), connection_id='mcp_127.0.0.1_9_mcp', connection=connection, environment_id='synthetic')
        self.assertEqual(document['id'], 'mcp_127.0.0.1_9_mcp')
        self.assertEqual([tool['name'] for tool in document['tools']], ['alpha', 'beta'])
        complete = {'contract_version': 1, 'provider': '数据团队', 'version': '1', 'toolsets': [
            {'id': 'left', 'registration_id': 'team:left', 'title': '左', 'description': '左组', 'tools': ['alpha']},
            {'id': 'right', 'title': '右', 'description': '右组', 'provider': '另一组', 'version': '2', 'tools': ['beta']}]}
        document = contracts_from_discovery(discovered(tools, complete), connection_id='mcp_127.0.0.1_9_mcp', connection=connection, environment_id='synthetic')
        identities = {item['registration_id'] for item in document['registrations']}
        self.assertEqual(identities, {'team:left', 'mcp_127.0.0.1_9_mcp:right'})


class TableProviderAdmissionTests(unittest.TestCase):
    def test_import_stays_closed_until_admission_and_admission_does_not_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with sqlite3.connect(root / 'synthetic.db') as db:
                db.execute('CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
                db.execute("INSERT INTO SYN_GRID VALUES ('SYN-1','合成电网')")
            database = {'driver': 'sqlite', 'source_id': 'synthetic-team', 'data_path': str(root / 'synthetic.db'), 'schemas': ['main'], 'origin': 'synthetic'}
            config = root / 'provider.json'
            config.write_text(json.dumps({'database': database}))
            token = 'provider-admission-token'
            app = Authentication(create_provider(config).streamable_http_app(), token)
            sock = socket.socket()
            sock.bind(('127.0.0.1', 0))
            sock.listen()
            provider = uvicorn.Server(uvicorn.Config(app, log_level='error', timeout_graceful_shutdown=2))
            async def serve():
                await provider.serve(sockets=[sock])
            thread = threading.Thread(target=lambda: anyio.run(serve), daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if provider.started:
                        break
                    time.sleep(0.05)
                else:
                    self.fail('table provider did not start')
                port = sock.getsockname()[1]
                gateway_config = root / 'gateway.json'
                gateway_config.write_text(json.dumps({'limits': {'cache_path': None}, 'data_environment': 'synthetic', 'toolset_sources': []}))
                with patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(root / 'state'), 'TABLE_MCP_AUTH': 'Bearer ' + token}):
                    server = create_server(Gateway.from_file(gateway_config))
                    identity = id(server)
                    with TestClient(server.streamable_http_app()) as client:
                        imported = client.post('/admin/toolsets', json={'action': 'import_mcp', 'url': f'http://127.0.0.1:{port}/mcp', 'headers_env': {'Authorization': 'TABLE_MCP_AUTH'}})
                        self.assertEqual(imported.status_code, 200, imported.text)
                        body = imported.json()
                        self.assertEqual(body['status'], 'imported')
                        self.assertEqual(body['held_toolsets'], ['table_catalog', 'table_records'])
                        self.assertEqual(body['updated_toolsets'], [])
                        self.assertNotIn('catalog_list_tables', body['published_tools'])
                        self.assertNotIn(token, json.dumps(body))
                        names = lambda: {tool.name for tool in asyncio.run(server.list_tools())}
                        self.assertTrue({'catalog_list_tables', 'catalog_describe_table', 'catalog_read_rows'}.isdisjoint(names()))
                        stored = json.dumps([path.read_text() for path in (root / 'state').rglob('*.json')])
                        self.assertNotIn(token, stored)
                        self.assertIn('table-data-provider:table_catalog', stored)
                        self.assertIn('\\"provider_id\\": \\"table-data-provider\\"', stored)
                        opened = client.post('/admin/toolsets', json={'action': 'set_activation', 'toolset_id': 'table_catalog', 'enabled': True})
                        self.assertEqual(opened.status_code, 200, opened.text)
                        self.assertIn('catalog_list_tables', names())
                        self.assertNotIn('native_records', names())
                        self.assertEqual(id(server), identity)
                        async def call_and_release():
                            response = await server.call_tool('catalog_list_tables', {})
                            from data_gateway.mcp_session_pool import POOL
                            await POOL.aclose()
                            return response
                        response = asyncio.run(call_and_release())
                        self.assertFalse(response.isError, response)
                        self.assertIn('SYN_GRID', json.dumps(response.structuredContent, ensure_ascii=False))
                        suspended = client.post('/admin/toolsets', json={'action': 'set_activation', 'provider_id': 'table-data-provider', 'enabled': False})
                        self.assertEqual(suspended.status_code, 200, suspended.text)
                        self.assertNotIn('catalog_list_tables', names())
                        suspended_group = next(group for group in suspended.json()['toolsets'] if group['id'] == 'table_catalog')
                        self.assertTrue(suspended_group['enabled'])
                        self.assertFalse(suspended_group['provider_enabled'])
                        self.assertNotIn('catalog_list_tables', suspended_group['published_tools'])
                        held_group = next(group for group in suspended.json()['toolsets'] if group['id'] == 'table_records')
                        self.assertFalse(held_group['enabled'])
                        self.assertFalse(held_group['provider_enabled'])
                        restored = client.post('/admin/toolsets', json={'action': 'set_activation', 'provider_id': '接入示范', 'enabled': True})
                        self.assertEqual(restored.status_code, 200, restored.text)
                        self.assertIn('catalog_list_tables', names())
                        self.assertNotIn('native_records', names())
                        restored_group = next(group for group in restored.json()['toolsets'] if group['id'] == 'table_catalog')
                        self.assertTrue(restored_group['provider_enabled'])
                        unknown = client.post('/admin/toolsets', json={'action': 'set_activation', 'provider_id': 'missing-provider', 'enabled': False})
                        self.assertEqual(unknown.status_code, 400, unknown.text)
                        updated = client.post('/admin/toolsets', json={'action': 'import_mcp', 'url': f'http://127.0.0.1:{port}/mcp', 'headers_env': {'Authorization': 'TABLE_MCP_AUTH'}})
                        self.assertEqual(updated.status_code, 200, updated.text)
                        self.assertEqual(updated.json()['status'], 'imported')
                        self.assertEqual(updated.json()['held_toolsets'], ['table_records'])
                        self.assertEqual(updated.json()['updated_toolsets'], ['table_catalog'])
                        self.assertIn('catalog_list_tables', names())
                        closed = client.post('/admin/toolsets', json={'action': 'set_activation', 'toolset_id': 'table_catalog', 'enabled': False})
                        self.assertEqual(closed.status_code, 200, closed.text)
                        self.assertNotIn('catalog_list_tables', names())
                        self.assertEqual(id(server), identity)
            finally:
                provider.should_exit = True
                thread.join(timeout=5)
                sock.close()

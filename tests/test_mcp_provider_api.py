import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from mcp.types import CallToolResult, TextContent
from starlette.testclient import TestClient

from data_gateway.server import BearerMiddleware, create_server
from data_gateway.service import Gateway


class MCPProviderAPITests(unittest.TestCase):
    def test_preview_apply_open_call_refresh_and_auth_without_local_database(self):
        native = {'name': 'echo', 'description': 'Native fixture',
                  'inputSchema': {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': ['value']},
                  'outputSchema': {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': ['value']},
                  'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}
        discovered = {'tools': {'echo': native}, 'server': {'name': 'fixture', 'version': '1'}, 'descriptor': None}
        async def handler(**arguments):
            return CallToolResult(content=[TextContent(type='text', text='native-content')], structuredContent=arguments)
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': tmp}):
            config = Path(tmp) / 'gateway.json'
            config.write_text(json.dumps({'toolset_sources': [], 'limits': {'cache_path': None}}))
            server = create_server(Gateway.from_file(config))
            app = BearerMiddleware(server.streamable_http_app(), 'reader', 'manager')
            with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovered)), \
                 patch('data_gateway.toolset_import.discover', new=AsyncMock(return_value={'echo': native})), \
                 patch('data_gateway.toolset_transports.transport_handler', return_value=handler), TestClient(app) as client:
                headers = {'Authorization': 'Bearer manager'}
                payload = {'action': 'preview_mcp_provider', 'provider_id': 'team', 'provider_name': 'Fixture team',
                           'url': 'http://upstream.invalid/mcp', 'authorization': 'private-fixture'}
                self.assertEqual(client.post('/admin/toolsets', json=payload, headers={'Authorization': 'Bearer reader'}).status_code, 401)
                self.assertEqual(client.post('/admin/toolsets', json=payload, headers={**headers, 'Origin': 'http://other.invalid'}).status_code, 403)
                preview = client.post('/admin/toolsets', json=payload, headers=headers)
                self.assertEqual(preview.status_code, 200, preview.text)
                self.assertNotIn('private-fixture', preview.text)
                ticket = preview.json()
                applied = client.post('/admin/toolsets', json={'action': 'apply_mcp_refresh', 'ticket': ticket['ticket'], 'generation': ticket['generation']}, headers=headers)
                self.assertEqual(applied.status_code, 200, applied.text)
                self.assertNotIn('team__echo', {t.name for t in asyncio.run(server.list_tools())})
                group = ticket['document']['registrations'][0]['id']
                opened = client.post('/admin/toolsets', json={'action': 'set_activation', 'toolset_id': group, 'enabled': True}, headers=headers)
                self.assertEqual(opened.status_code, 200, opened.text)
                self.assertIn('team__echo', {t.name for t in asyncio.run(server.list_tools())})
                response = asyncio.run(server.call_tool('team__echo', {'value': 'exact'}))
                self.assertEqual(response.structuredContent, {'value': 'exact'})
                self.assertEqual(response.content[0].text, 'native-content')
                connection = ticket['refresh']['connection_id']
                refreshed = client.post('/admin/toolsets', json={'action': 'refresh_mcp', 'connection_id': connection}, headers=headers)
                self.assertEqual(refreshed.status_code, 200, refreshed.text)
                names = [t['name'] for d in refreshed.json()['document']['registrations'] for t in d['tools']]
                self.assertEqual(names, ['team__echo'])
                changed = deepcopy(native)
                changed['description'] = 'Changed upstream snapshot'
                with patch('data_gateway.toolset_import.discover', new=AsyncMock(return_value={'echo': changed})):
                    rejected = client.post('/admin/toolsets', json={'action': 'apply_mcp_refresh', 'ticket': refreshed.json()['ticket'], 'generation': refreshed.json()['generation']}, headers=headers)
                self.assertEqual(rejected.status_code, 400, rejected.text)
                self.assertIn('team__echo', {t.name for t in asyncio.run(server.list_tools())})
                disabled = client.post('/admin/toolsets', json={'action': 'set_activation', 'toolset_id': group, 'enabled': False}, headers=headers)
                current_generation = client.post('/admin/toolsets', json={'action': 'catalog'}, headers=headers).json()['generation']
                self.assertEqual(disabled.status_code, 200)
                for extra in ({}, {'generation': None}, {'generation': current_generation}):
                    stale = client.post('/admin/toolsets', json={'action': 'apply_mcp_refresh', 'ticket': refreshed.json()['ticket'], **extra}, headers=headers)
                    self.assertEqual(stale.status_code, 400, stale.text)
                self.assertNotIn('team__echo', {t.name for t in asyncio.run(server.list_tools())})

    def test_legacy_refresh_rejects_publication_during_discovery(self):
        from data_gateway.toolset_management import ToolsetManagement
        from test_registration_contract import document
        native = {'name': 'echo', 'inputSchema': {'type': 'object'}, 'outputSchema': {'type': 'object'},
                  'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': tmp}):
            config = Path(tmp) / 'gateway.json'
            config.write_text(json.dumps({'toolset_sources': [], 'data_environment': 'synthetic', 'limits': {'cache_path': None}}))
            gateway = Gateway.from_file(config)
            manager = ToolsetManagement(gateway, Path(tmp))
            with patch('data_gateway.toolset_management.ToolsetManagement', return_value=manager):
                server = create_server(gateway)
            async def changed(connection):
                manager.publish_contract(document())
                return {'tools': {'echo': native}, 'server': {'name': 'fixture'}, 'descriptor': None}
            with patch('data_gateway.toolset_import.inspect_mcp', side_effect=changed), TestClient(server.streamable_http_app()) as client:
                response = client.post('/admin/toolsets', json={'action': 'refresh_mcp', 'url': 'http://upstream.invalid/mcp'})
                self.assertEqual(response.status_code, 400, response.text)
                self.assertIn('Registration changed', response.json()['error'])
                self.assertIn('team:contract_team', manager.documents())
                self.assertEqual(manager.tickets, {})

import unittest
from unittest.mock import AsyncMock, patch

class ProviderRegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_requires_explicit_identity(self):
        from data_gateway.mcp_provider_registration import preview_provider
        with self.assertRaises(ValueError):
            await preview_provider({'url': 'http://localhost:8080/mcp'}, registry=None, management=None, environment_id=None)

    async def test_new_provider_namespaces_and_records_source(self):
        from data_gateway.mcp_provider_registration import preview_provider
        class Management:
            generation = 'g'
            tickets = {}
            def documents(self): return {}
            def remember(self, connection, tools):
                self.tickets['ticket'] = {'connection': connection, 'tools': tools}
                return 'ticket'
            def preview(self, document): return {'generation': 'g'}
        tool = {'name': 'read', 'description': 'read', 'inputSchema': {'type': 'object'}, 'outputSchema': {'type': 'object'}, 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}}
        discovery = {'tools': {'read': tool}, 'server': {'name': 'remote'}, 'descriptor': None}
        with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovery)):
            result = await preview_provider({'url': 'http://localhost:8080/mcp', 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=Management(), environment_id=None)
        doc = result['document']['registrations'][0]
        self.assertEqual(doc['tools'][0]['name'], 'team__read')
        self.assertEqual(doc['metadata']['provider_id'], 'team')
        self.assertEqual(doc['metadata']['provider_type'], 'mcp_service')

    async def test_existing_non_provider_source_cannot_be_claimed(self):
        from data_gateway.mcp_provider_registration import preview_provider
        from data_gateway.toolset_import import connection_identity
        url = 'http://localhost:8080/mcp'; key = connection_identity(url)
        class Management:
            generation = 'g'
            def documents(self): return {'old': {'provider': 'Team', 'metadata': {'provider_id': 'team', 'mcp_refresh': {'connection_id': key}}, 'connections': {key: {'url': url}}}}
        with self.assertRaises(ValueError):
            await preview_provider({'url': url, 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=Management(), environment_id=None)

    async def test_same_provider_cannot_claim_another_source(self):
        from data_gateway.mcp_provider_registration import preview_provider
        class Management:
            generation = 'g'
            def documents(self): return {'old': {'provider': 'Team', 'metadata': {'provider_id': 'team', 'provider_type': 'mcp_service', 'mcp_refresh': {'connection_id': 'old'}}}}
        with self.assertRaises(ValueError):
            await preview_provider({'url': 'http://localhost:8080/mcp', 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=Management(), environment_id=None)

    async def test_preview_does_not_overwrite_old_secret(self):
        import os, tempfile
        from data_gateway.connection_secrets import lookup, save
        from data_gateway.mcp_provider_registration import preview_provider
        from data_gateway.toolset_import import _credential_variable
        url = 'http://localhost:8080/mcp'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': tmp}):
            key = _credential_variable(url); save(key, 'Bearer old')
            class Management:
                generation = 'g'
                def documents(self): return {}
            with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(side_effect=ValueError('failed'))):
                with self.assertRaises(ValueError):
                    await preview_provider({'url': url, 'authorization': 'new', 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=Management(), environment_id=None)
            self.assertEqual(lookup(key), 'Bearer old')

    async def test_publish_enable_refresh_and_reject_drift(self):
        import json, tempfile
        from pathlib import Path
        from data_gateway.service import Gateway
        from data_gateway.toolset_management import ToolsetManagement
        from data_gateway.mcp_provider_registration import preview_provider
        from data_gateway.mcp_refresh import verify_refresh_snapshot
        tool = {'name': 'read', 'inputSchema': {'type': 'object'}, 'outputSchema': {'type': 'object'}, 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}
        discovery = {'tools': {'read': tool}, 'server': {'name': 'remote'}, 'descriptor': None}
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'gateway.json'
            config.write_text(json.dumps({'limits': {'cache_path': None}, 'toolset_sources': []}))
            manager = ToolsetManagement(Gateway.from_file(config), Path(tmp) / 'state')
            payload = {'url': 'http://localhost:8080/mcp', 'provider_id': 'team', 'provider_name': 'Team'}
            with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovery)):
                first = await preview_provider(payload, registry=None, management=manager, environment_id=None)
                manager.publish_contract(first['document'], expected_generation=first['generation'], hold_new_toolsets=True)
                doc = first['document']['registrations'][0]
                manager.set_activation(toolset_id=doc['id'], enabled=True)
                updated = await preview_provider({'connection_id': first['refresh']['connection_id'], 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=manager, environment_id=None)
                self.assertEqual(updated['document']['registrations'][0]['tools'][0]['name'], 'team__read')
                self.assertEqual(updated['document']['registrations'][0]['tools'][0]['execution']['target'], first['refresh']['connection_id'] + '/read')
                self.assertEqual(updated['refresh']['classification_status'], 'preserved')
                changed = {'read': {**tool, 'description': 'changed'}}
                with self.assertRaises(ValueError):
                    verify_refresh_snapshot(updated['document']['registrations'], {first['refresh']['connection_id']: changed})

    async def test_refresh_preserves_classification_and_quarantines_new_tool(self):
        from data_gateway.mcp_provider_registration import preview_provider
        class Management:
            generation = 'g'
            def __init__(self): self.current = {}; self.tickets = {}
            def documents(self): return self.current
            def remember(self, connection, tools): self.tickets['t'] = {}; return 't'
            def preview(self, document): return {'generation': 'g'}
        manager = Management()
        native = lambda name: {'name': name, 'inputSchema': {'type': 'object'}, 'outputSchema': {'type': 'object'}, 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}
        discovery = {'tools': {'read': native('read')}, 'server': {}, 'descriptor': None}
        payload = {'url': 'http://localhost:8080/mcp', 'provider_id': 'team', 'provider_name': 'Team'}
        with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovery)):
            first = await preview_provider(payload, registry=None, management=manager, environment_id=None)
        manager.current = {d['registration_id']: d for d in first['document']['registrations']}
        discovery['tools']['extra'] = native('extra')
        discovery['descriptor'] = {'contract_version': 1, 'toolsets': []}
        with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovery)):
            result = await preview_provider({'connection_id': first['refresh']['connection_id'], 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=manager, environment_id=None)
        self.assertEqual(result['refresh']['classification_status'], 'preserved')
        self.assertEqual(result['refresh']['unclassified'], ['extra'])
        self.assertEqual(result['document']['registrations'][1]['id'], 'team__unclassified')
        manager.current = {d['registration_id']: d for d in result['document']['registrations']}
        classification = {'contract_version': 1, 'version': '1', 'toolsets': [{'id': 'default', 'title': 'Team', 'description': 'Tools', 'tools': ['read', 'extra']}]}
        with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovery)):
            updated = await preview_provider({'connection_id': first['refresh']['connection_id'], 'provider_id': 'team', 'provider_name': 'Team', 'classification': classification}, registry=None, management=manager, environment_id=None)
        self.assertEqual(updated['refresh']['ready'], ['extra', 'read'])
        self.assertEqual(updated['document']['registrations'][0]['id'], 'team__default')

    async def test_service_headers_are_private_and_refresh_does_not_resolve_service(self):
        import os, tempfile
        from data_gateway.mcp_provider_registration import preview_provider
        from data_gateway.connection_secrets import lookup
        class Registry:
            def resolve(self, key): return {'url': 'http://localhost:9090/mcp', 'headers': {'X-API-Key': 'secret-value'}}
        class Management:
            generation = 'g'
            def __init__(self): self.current = {}; self.tickets = {}
            def documents(self): return self.current
            def remember(self, connection, tools): self.tickets['t'] = {'connection': connection}; return 't'
            def preview(self, doc): return {'generation': 'g'}
        tool = {'name': 'read', 'inputSchema': {'type': 'object'}, 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False}}
        discovery = {'tools': {'read': tool}, 'server': {}, 'descriptor': None}
        manager = Management()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': tmp}), patch('data_gateway.mcp_provider_registration.inspect_mcp', new=AsyncMock(return_value=discovery)):
            result = await preview_provider({'service_id': 'service', 'provider_id': 'team', 'provider_name': 'Team'}, registry=Registry(), management=manager, environment_id=None)
            self.assertNotIn('secret-value', str(result))
            ref = manager.tickets['t']['connection']['headers_env']['X-API-Key']
            self.assertEqual(lookup(ref), 'secret-value')
            manager.current = {d['registration_id']: d for d in result['document']['registrations']}
            again = await preview_provider({'service_id': 'service', 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=manager, environment_id=None)
            self.assertEqual(again['document']['registrations'][0]['metadata']['mcp_service_id'], 'service')

    async def test_concurrent_publication_rejects_preview_without_ticket(self):
        from data_gateway.mcp_provider_registration import preview_provider
        class Management:
            generation = 'old'
            tickets = {}
            def documents(self): return {}
            def preview(self, doc): return {'generation': self.generation}
            def remember(self, connection, tools): self.tickets['bad'] = {}; return 'bad'
        manager = Management()
        async def inspect(connection):
            manager.generation = 'new'
            return {'tools': {'read': {'name': 'read', 'inputSchema': {'type': 'object'}}}, 'server': {}, 'descriptor': None}
        with patch('data_gateway.mcp_provider_registration.inspect_mcp', new=inspect):
            with self.assertRaisesRegex(ValueError, 'changed during preview'):
                await preview_provider({'url': 'http://localhost:8080/mcp', 'provider_id': 'team', 'provider_name': 'Team'}, registry=None, management=manager, environment_id=None)
        self.assertEqual(manager.tickets, {})

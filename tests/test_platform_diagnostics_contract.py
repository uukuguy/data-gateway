import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from data_gateway.instance_context import InstanceContext
from data_gateway.server import create_server
from data_gateway.toolset_management import ToolsetManagement


class PlatformDiagnosticsContractTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        path = self.root / 'gateway.json'
        path.write_text(json.dumps({'toolset_sources': [], 'limits': {'cache_path': None}}))
        self.gateway = InstanceContext.from_file(path)
        with patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(self.root / 'state')}):
            self.server = create_server(self.gateway)

    def test_zero_toolset_instance_explains_diagnostics(self):
        async def run():
            discovered = (await self.server.call_tool('discover_gateway', {})).structuredContent['data']
            self.assertEqual(discovered['toolsets'], [])
            self.assertIn('diagnostics', [c['id'] for c in discovered['concepts']])
            response = await self.server.call_tool('describe_gateway_contract', {'concept': 'diagnostics'})
            self.assertEqual(response.structuredContent['data']['scope'], 'platform')
            self.assertIn('task_id', response.structuredContent['data']['definition']['fields'])
            self.assertEqual(len(response.structuredContent['data']['available_tools']), 5)
        asyncio.run(run())

    def test_guide_explains_catalog_query_and_provider_namespaces(self):
        async def run():
            response = await self.server.call_tool('describe_gateway_contract', {})
            rules = response.structuredContent['data']['rules']
            self.assertTrue(all(isinstance(rule, str) for rule in rules))
            self.assertTrue(any('self_description' in rule for rule in rules))
            self.assertTrue(any('capability摘要' in rule for rule in rules))
            self.assertTrue(any('contract_updated_at' in rule for rule in rules))
            concept = await self.server.call_tool('describe_gateway_contract', {'concept': 'mcp_services'})
            definition = concept.structuredContent['data']['definition']
            self.assertIn('独立部署', definition['meaning'])
            self.assertIsInstance(definition['rules'], list)
            self.assertIn('discover_gateway', self.server.instructions)
            self.assertIn('describe_gateway_contract', self.server.instructions)
            self.assertIn('check_gateway_contract', self.server.instructions)
        asyncio.run(run())

    def test_all_platform_responses_echo_application_context(self):
        async def run():
            metadata = {'task_id': 'synthetic-study', 'run_id': 'revision-1', 'trace_id': 'trace-1'}
            for name, arguments in [('discover_gateway', {}), ('discover_business_services', {}),
                                    ('discover_data_capabilities', {}), ('check_gateway_contract', {}),
                                    ('describe_gateway_contract', {'concept': 'diagnostics'})]:
                original = self.server.get_context
                context = SimpleNamespace(request_context=SimpleNamespace(
                    meta=SimpleNamespace(model_dump=lambda: {'gateway/diagnostics': metadata})))
                first = True
                def get_context():
                    nonlocal first
                    if first:
                        first = False
                        return context
                    return original()
                with patch.object(self.server, 'get_context', side_effect=get_context):
                    response = await self.server.call_tool(name, arguments)
                provenance = response.structuredContent['provenance']
                self.assertEqual(provenance.get('task_id'), metadata['task_id'], name)
                self.assertEqual(provenance.get('run_id'), metadata['run_id'], name)
                self.assertEqual(provenance.get('chain_scope'), 'task_correlated', name)
        asyncio.run(run())

    def test_default_contracts_do_not_own_platform_diagnostics(self):
        from data_gateway.default_installation import definitions
        for document in definitions():
            self.assertNotIn('diagnostics', document.get('concepts', {}), document['id'])

    def test_provider_cannot_replace_platform_diagnostics(self):
        from test_registration_contract import document
        contract = document()
        contract['concepts'] = {'diagnostics': {'purpose': 'provider replacement'}}
        manager = ToolsetManagement(self.gateway, self.root / 'other-state')
        with self.assertRaisesRegex(ValueError, 'Conflicting registered contract: diagnostics'):
            manager.publish_contract(contract)


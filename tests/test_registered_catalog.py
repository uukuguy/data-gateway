import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from data_gateway.service import Gateway
from data_gateway.server import create_server
from data_gateway.tool_profiles import ALL_TOOLS, publication


def gateway(tmp_path, **settings):
    path = tmp_path / 'gateway.json'
    path.write_text(json.dumps({'limits': {'cache_path': None}, **settings}))
    return Gateway.from_file(path)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_every_tool_has_one_registered_owner(self):
        tmp_path = self.root
        profile = publication(gateway(tmp_path))
        members = [name for group in profile['toolsets'] for name in group['tools']]
        expected_members = ALL_TOOLS - set(profile['platform_tools'])
        assert len(members) == len(set(members)) == len(expected_members)
        assert len(members) >= 76
        assert 'query_measurement_batch' in members
        assert (set(members) | set(profile['platform_tools'])) == ALL_TOOLS
        assert 'list_source_tables' not in members
        assert 'prepare_measurement_query' in members
        assert len(profile['platform_tools']) == 5


    def test_disabled_toolset_is_hidden_and_cannot_be_called(self):
        tmp_path = self.root
        instance = gateway(tmp_path, tool_selection={'toolsets': {'weather': False}})
        profile = publication(instance)
        assert profile['tool_availability']['query_grid_weather']['status'] == 'disabled'
        assert 'query_grid_weather' not in profile['published_tools']
        assert any(g['id'] == 'weather' and not g['enabled'] for g in profile['toolsets'])
        server = create_server(instance)
        async def check():
            assert 'query_grid_weather' not in {t.name for t in await server.list_tools()}
            with self.assertRaisesRegex(Exception, 'Unknown tool'):
                await server.call_tool('query_grid_weather', {})
        asyncio.run(check())


    def test_parent_disable_wins_and_unknown_configuration_fails(self):
        tmp_path = self.root
        instance = gateway(tmp_path, tool_selection={'toolsets': {'operation': False}, 'tools': {'query_object_series': True}})
        assert 'query_object_series' not in publication(instance)['published_tools']
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            create_server(gateway(tmp_path, tool_selection={'tools': {'typo': False}}))


    def test_server_registry_contains_real_schemas_and_disabled_members(self):
        tmp_path = self.root
        server = create_server(gateway(tmp_path, tool_selection={'tools': {'query_grid_weather': False}}))
        registry = server.data_tool_registry
        expected_members = ALL_TOOLS - set(server.toolset_runtime.catalog()['platform_tools'])
        assert len(registry.tools) == len(expected_members)
        assert registry.names['query_grid_weather'] == 'query_grid_weather'
        tool = registry.tools['query_grid_weather']
        assert tool.input_schema['properties']
        assert tool.output_schema
        assert not server.toolset_runtime.states['query_grid_weather']['enabled']
        assert tool.execution.kind == 'local'

    def test_default_mcp_schemas_match_registry(self):
        server = create_server(gateway(self.root))
        async def check():
            tools = {t.name: t for t in await server.list_tools()}
            assert 'find_operation_data' not in tools
            assert 'not_configured' not in json.dumps(server.toolset_runtime.catalog().get('tool_availability', {}))
            for name, definition in server.data_tool_registry.tools.items():
                if name not in tools:
                    continue
                assert definition.input_schema == tools[name].inputSchema
                assert definition.output_schema == tools[name].outputSchema
            response = await server.call_tool('discover_gateway', {})
            assert 'find_operation_data' not in {item['name'] for item in response.structuredContent['data']['tools']}
        asyncio.run(check())

    def test_agent_discovery_lists_only_admitted_providers(self):
        server = create_server(gateway(self.root))
        async def check():
            for name in ('discover_gateway', 'discover_business_services', 'discover_data_capabilities'):
                data = (await server.call_tool(name, {})).structuredContent['data']
                text = json.dumps(data, ensure_ascii=False)
                self.assertNotIn('电科院内网服务总线', text, name)
                self.assertNotIn('find_operation_data', text, name)
                self.assertNotIn('list_source_tables', text, name)
                self.assertNotIn('not_configured', text, name)
                self.assertNotIn('disabled', text, name)
                self.assertTrue(data['runtime']['multiple_providers'])
                self.assertIn('扩展', data['runtime']['roles'])
                self.assertEqual([item['name'] for item in data['providers']], ['电科院达梦数据库'])
                self.assertEqual(data['providers'][0]['role'], '主')
                self.assertEqual(sum(item['role'] == '主' for item in data['providers']), 1)
                self.assertEqual(data['runtime']['selection_policy_version'], 'provider-selection/1')
                self.assertEqual(data['runtime']['selection_policy_revision'], data['contract_revision'])
                self.assertTrue(all(group['enabled'] for group in data['toolsets']))
            admin = server.toolset_runtime.catalog()
            self.assertTrue(any(group['provider'] == '电科院内网服务总线' and group['enabled'] is False for group in admin['toolsets']))
        asyncio.run(check())

    def test_all_data_toolsets_can_be_disabled(self):
        from data_gateway.grid_tool_catalog import GRID_TOOLSETS as TOOLSETS, PLATFORM_TOOLS
        server = create_server(gateway(self.root, tool_selection={'toolsets': {key: False for key in TOOLSETS}}))
        async def check():
            names={t.name for t in await server.list_tools()}
            assert PLATFORM_TOOLS <= names
            assert 'query_grid_weather' not in names
            assert 'find_operation_data' not in names
            response = await server.call_tool('discover_gateway', {})
            discovered={t['name'] for t in response.structuredContent['data']['tools']}
            assert 'query_grid_weather' not in discovered
            assert 'find_operation_data' not in discovered
        asyncio.run(check())

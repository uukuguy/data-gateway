import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from data_gateway.service import Gateway
from data_gateway.server import create_server


def echo(value: str):
    return {'value': value}


class UniformToolsetsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def server(self, sources, **config):
        path = self.root / 'config.json'
        path.write_text(json.dumps({'limits': {'cache_path': None}, 'toolset_sources': sources, **config}))
        return create_server(Gateway.from_file(path))

    def manifest(self, **overrides):
        data = {'contract_version': 1, 'id': 'example', 'title': '示例工具集',
                'description': '不依赖数据环境的文本验证', 'provider': '测试提供方', 'version': '1.0',
                'tools': [{'name': 'echo', 'description': '返回提交文本', 'environment_required': False,
                           'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False},
                           'input_schema': {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': ['value'], 'additionalProperties': False},
                           'output_schema': {'type': 'object', 'properties': {'value': {'type': 'string'}}, 'required': ['value']},
                           'execution': {'kind': 'local', 'target': 'test_uniform_toolsets:echo'}}]}
        data.update(overrides)
        path = self.root / 'example.json'
        path.write_text(json.dumps(data))
        return str(path)

    def test_zero_registration_does_not_load_data_definitions(self):
        with patch('data_gateway.tool_profiles.publication', side_effect=AssertionError('data catalog loaded')):
            server = self.server([])
            async def check():
                tools = await server.list_tools()
                self.assertEqual(len(tools), 5)
                for name in ['discover_gateway', 'discover_business_services', 'discover_data_capabilities']:
                    response = await server.call_tool(name, {})
                    self.assertEqual(response.structuredContent['data']['toolsets'], [])
            asyncio.run(check())

    def test_external_only_is_self_describing_and_callable(self):
        server = self.server([self.manifest()])
        async def check():
            tools = {t.name: t for t in await server.list_tools()}
            self.assertEqual(len(tools), 6)
            result = await server.call_tool('echo', {'value': 'hello'})
            self.assertEqual(result.structuredContent, {'value': 'hello'})
            result = await server.call_tool('describe_gateway_contract', {'tool_name': 'echo'})
            self.assertEqual(result.structuredContent['data']['input_schema'], tools['echo'].inputSchema)
            self.assertEqual(result.structuredContent['data']['toolset_id'], 'example')
        asyncio.run(check())

    def test_disabled_external_tool_cannot_execute(self):
        server = self.server([self.manifest()], tool_selection={'toolsets': {'example': False}})
        async def check():
            self.assertNotIn('echo', [t.name for t in await server.list_tools()])
            with self.assertRaisesRegex(Exception, 'Unknown tool'):
                await server.call_tool('echo', {'value': 'hello'})
        asyncio.run(check())

    def test_data_bound_tool_requires_matching_environment(self):
        path = Path(self.manifest())
        data = json.loads(path.read_text())
        data['tools'][0]['environment_required'] = True
        data['tools'][0]['execution']['environment_id'] = 'production'
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'environment'):
            self.server([str(path)], data_environment='synthetic')

    def test_extend_existing_toolset_without_core_changes(self):
        first = self.manifest()
        data = json.loads(Path(first).read_text())
        data['extend'] = True
        data['provider'] = '第二提供方'
        data['tools'][0]['name'] = 'echo_again'
        second = self.root / 'extension.json'
        second.write_text(json.dumps(data))
        server = self.server([first, str(second)])
        async def check():
            response = await server.call_tool('discover_gateway', {})
            groups = response.structuredContent['data']['toolsets']
            self.assertEqual(len(groups), 1)
            self.assertEqual(set(groups[0]['tools']), {'echo', 'echo_again'})
            response = await server.call_tool('echo_again', {'value': 'extended'})
            self.assertEqual(response.structuredContent, {'value': 'extended'})
        asyncio.run(check())

    def test_mixed_provider_and_external_registration(self):
        server = self.server(['python:data_gateway.grid_toolsets:load', self.manifest()])
        async def check():
            names = {t.name for t in await server.list_tools()}
            self.assertIn('echo', names)
            self.assertIn('discover_data_inventory', names)
            self.assertIn('resolve_region_scope', names)
            self.assertNotIn('query_object_series', names)
            self.assertNotIn('execute_readonly_sql', names)
            self.assertEqual(len(names), 9)
            response = await server.call_tool('discover_data_capabilities', {})
            self.assertNotIn('database_series', response.structuredContent['data'])
            self.assertIn('discover_data_inventory', names)
        asyncio.run(check())

    def test_rejects_name_collision_and_remote_schema_references(self):
        first = self.manifest()
        with self.assertRaises(ValueError):
            self.server([first, first])
        data = json.loads(Path(first).read_text())
        data['tools'][0]['input_schema']['$ref'] = 'https://invalid.example/schema'
        Path(first).write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'self-contained'):
            self.server([first])

    def test_real_mcp_session_discovers_and_calls_external_tool(self):
        from mcp.shared.memory import create_connected_server_and_client_session
        server = self.server([self.manifest()])
        async def check():
            async with create_connected_server_and_client_session(server._mcp_server) as client:
                names = {t.name for t in (await client.list_tools()).tools}
                self.assertEqual(len(names), 6)
                response = await client.call_tool('echo', {'value': 'protocol'})
                self.assertEqual(response.structuredContent, {'value': 'protocol'})
                response = await client.call_tool('echo', {'value': 12})
                self.assertTrue(response.isError)
        asyncio.run(check())

    def test_platform_interfaces_do_not_call_data_discovery(self):
        path = self.root / 'config.json'
        path.write_text(json.dumps({'limits': {'cache_path': None}}))
        gateway = Gateway.from_file(path)
        server = create_server(gateway)
        async def check():
            with patch.object(gateway, 'discover_data_capabilities', side_effect=AssertionError('data read')):
                with patch.object(gateway, 'discover_business_services', side_effect=AssertionError('data read')):
                    for name in ['discover_gateway', 'discover_business_services', 'discover_data_capabilities', 'describe_gateway_contract', 'check_gateway_contract']:
                        response = await server.call_tool(name, {})
                        self.assertFalse(response.isError)
        asyncio.run(check())

    def test_origin_cannot_be_relabelled_as_synthetic(self):
        from data_gateway.contracts import Settings
        with self.assertRaisesRegex(ValueError, 'environment'):
            Settings.model_validate({'data_environment': 'synthetic', 'database': {'driver': 'sqlite', 'data_path': 'never-opened.db', 'source_id': 'fixture'}})

    def test_object_catalog_contains_data_definitions_not_toolset_catalog(self):
        import sqlite3
        from data_gateway.contracts import result
        with sqlite3.connect(self.root / 'objects.sqlite') as connection:
            connection.execute('CREATE TABLE SYN_GRID(ID TEXT PRIMARY KEY, NAME TEXT)')
        path = self.root / 'config.json'
        database = {'driver': 'sqlite', 'source_id': 'fixture', 'data_path': 'objects.sqlite', 'schemas': ['main']}
        from tests.binding_fixture import isolated_state, write_saved_binding
        write_saved_binding(self.root, database)
        path.write_text(json.dumps({'limits': {'cache_path': None}, 'data_backend': 'database', 'database': database}))
        gateway = Gateway.from_file(path)
        with isolated_state(self.root):
            server = create_server(gateway)
        async def check():
            with patch.object(gateway, '_business_response', return_value=result('ok', {'services': [{'id': 'old-group'}], 'object_types': [{'object_type': 'fixture'}]})):
                response = await server.call_tool('discover_object_catalog', {})
                self.assertNotIn('services', response.structuredContent['data'])
                self.assertEqual(response.structuredContent['data']['object_types'][0]['object_type'], 'fixture')
        asyncio.run(check())

    def test_data_inventory_is_callable_without_claiming_live_coverage(self):
        server = self.server(['python:data_gateway.grid_toolsets:load'])
        async def check():
            response = await server.call_tool('discover_data_inventory', {})
            self.assertFalse(response.isError)
            self.assertFalse(response.structuredContent['data']['live_data_verified'])
            self.assertNotIn('toolsets', response.structuredContent['data'])
            self.assertIn('database_series', response.structuredContent['data'])
        asyncio.run(check())

    def test_effect_annotations_must_be_explicit_not_inferred(self):
        path = Path(self.manifest())
        document = json.loads(path.read_text())
        document['tools'][0]['annotations'] = {'readOnlyHint': True, 'destructiveHint': False}
        path.write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, 'effect annotations'):
            self.server([str(path)])

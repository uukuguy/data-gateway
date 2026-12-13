"""Provider grants must constrain discovery and dispatch without global mutation."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_service_bus_coexistence as fixture


class ProviderAccessTests(unittest.TestCase):
    def setUp(self):
        fixture.CoexistenceTests.setUp(self)
        environment = patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR':str(Path(self.tmp.name) / 'state')})
        environment.start()
        self.addCleanup(environment.stop)

    def test_offline_spelling_hint_uses_only_authorized_publication(self):
        from data_gateway.provider_access import ProviderGrant, access_scope
        from data_gateway.server import create_server
        from data_gateway.toolset_runtime import ToolNotAvailable

        server = create_server(self.gateway)
        runtime = server.toolset_runtime
        offline = 'query_source_record'
        runtime.tools[offline] = runtime.tools['discover_measurement_services']
        for providers, suggest in [({'epri-service-bus'}, False), ({'epri-service-bus', 'grid-default'}, True)]:
            with access_scope(ProviderGrant(frozenset(providers))):
                with self.assertRaises(ToolNotAvailable) as denied:
                    asyncio.run(server._tool_manager.call_tool(offline, {}))
                self.assertEqual('query_source_records' in str(denied.exception), suggest)

    def test_revoked_request_stops_before_local_dispatch(self):
        from data_gateway.provider_access import ProviderGrant, access_scope
        from data_gateway.server import create_server

        server = create_server(self.gateway)
        with access_scope(ProviderGrant(frozenset({'grid-default'})), validate=lambda: False):
            with patch.object(server.toolset_runtime, 'call', side_effect=AssertionError('must not dispatch')):
                for name in ('query_source_records', 'discover_gateway'):
                    result = asyncio.run(server._tool_manager.call_tool(name, {}))
                    self.assertTrue(result.isError)
                    self.assertIs(result.structuredContent['executed'], False)
                    self.assertEqual(result.structuredContent['error']['code'], 'authorization_view_changed')

    def test_scope_filters_contracts_and_blocks_known_database_tool(self):
        from data_gateway.provider_access import ProviderGrant, access_scope
        from data_gateway.server import create_server
        with patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(Path(self.tmp.name) / 'state')}):
            server = create_server(self.gateway)
        async def run():
            all_names = {t.name for t in await server.list_tools()}
            with access_scope(ProviderGrant(frozenset({'epri-service-bus'}))):
                names = {t.name for t in await server.list_tools()}
                self.assertIn('discover_measurement_services', names)
                self.assertNotIn('query_source_records', names)
                with patch.object(server.toolset_runtime, 'call', side_effect=AssertionError('must not dispatch')):
                    for name in ('query_source_records', 'unknown_fixture_tool'):
                        with self.assertRaisesRegex(ValueError, 'not authorized') as denied:
                            await server.call_tool(name, {'table': 'main.EXAMPLE'})
                        self.assertEqual(denied.exception.reason, 'tool_not_authorized')
                result = await server.call_tool('discover_gateway', {})
                self.assertEqual(result.structuredContent['status'], 'ok', result)
                data = result.structuredContent['data']
                self.assertEqual({p['id'] for p in data['providers']}, {'epri-service-bus'})
                self.assertNotIn('query_source_records', json.dumps(data))
                self.assertEqual(data['access']['providers'], ['epri-service-bus'])
                self.assertEqual(data['data_sources'], [])
                hidden_schemas = set(server.toolset_runtime.schemas) - {item['id'] for item in data['schemas']}
                for schema in hidden_schemas:
                    with self.assertRaises(Exception):
                        await server.call_tool('describe_gateway_contract', {'schema_ref':schema})
                with self.assertRaises(Exception):
                    await server.call_tool('describe_gateway_contract', {'tool_name':'query_source_records'})
                self.assertEqual((await server.call_tool('discover_measurement_services', {})).structuredContent['status'], 'ok')
            self.assertEqual({t.name for t in await server.list_tools()}, all_names)
            async def scoped_names(providers):
                with access_scope(ProviderGrant(frozenset(providers))):
                    await asyncio.sleep(0)
                    return {t.name for t in await server.list_tools()}
            bus, database, unknown = await asyncio.gather(scoped_names({'epri-service-bus'}),
                scoped_names({'grid-default'}), scoped_names({'unknown-provider'}))
            self.assertNotIn('query_source_records', bus)
            self.assertIn('query_source_records', database)
            self.assertNotIn('discover_measurement_services', database)
            self.assertEqual(unknown, {t.name for t in server._tool_manager.platform.list_tools()})
        asyncio.run(run())

    def test_dictionary_binding_tracks_callers_provider_grant(self):
        from dataclasses import replace
        from data_gateway.provider_access import ProviderGrant, access_scope
        from data_gateway.server import create_server
        from scripts.build_dictionary_index import build

        root = Path(self.tmp.name)
        standard = root / "standards.jsonl"
        standard.write_text("", encoding="utf-8")
        index = root / "dictionary.sqlite"
        build(standard, index)
        with patch.dict("os.environ", {"DATA_GATEWAY_STANDARD_DICTIONARY": str(index)}):
            server = create_server(self.gateway)
        runtime = server.toolset_runtime
        existing = runtime.tools["discover_measurement_services"]
        name = "prepare_national_query"
        runtime.tools[name] = replace(existing, provider_metadata={"provider_id": "epri-national-dispatch-bus"})
        runtime.published.add(name)
        runtime.tools["search_national_directory"] = runtime.tools[name]
        runtime.published.add("search_national_directory")
        args = {
            "metric_id": "13052001", "object_id": "0101220000", "source_id": "0021220000",
            "start_time": "2026-06-15T12:00:00+08:00", "end_time": "2026-06-15T13:00:00+08:00",
        }
        partition = {"kind": "field", "scope": "SG_CON_PWRGRID_H_ISOTHERMALRATE_RESULT_2026"}

        async def run():
            with access_scope(ProviderGrant(frozenset({"epri-national-dispatch-bus"}))):
                allowed = (await server.call_tool("resolve_gateway_metric_query", args)).structuredContent
                self.assertEqual(allowed["data"]["tool"], name)
                self.assertFalse(allowed["data"]["requested_window_verified"])
                entry = (await server.call_tool("search_gateway_dictionary", {"query": "S02"})).structuredContent
                self.assertEqual(entry["data"]["navigation"][0]["tool"], "search_gateway_metric_bindings")
                entry = (await server.call_tool("search_gateway_dictionary", partition)).structuredContent
                self.assertEqual(entry["data"]["navigation"][0]["arguments"]["table"], partition["scope"])
            with access_scope(ProviderGrant(frozenset({"epri-service-bus"}))):
                denied = (await server.call_tool("resolve_gateway_metric_query", args)).structuredContent
                self.assertEqual(denied["gaps"][0]["reason"], "dictionary_source_unavailable")
                entry = (await server.call_tool("search_gateway_dictionary", {"query": "S02"})).structuredContent
                self.assertNotIn("navigation", entry["data"])
                entry = (await server.call_tool("search_gateway_dictionary", partition)).structuredContent
                self.assertNotIn("navigation", entry["data"])

        asyncio.run(run())


    def test_scoped_http_requests_and_management(self):
        from data_gateway.server import create_server, BearerMiddleware
        from starlette.testclient import TestClient
        with patch.dict('os.environ', {'DATA_GATEWAY_STATE_DIR': str(Path(self.tmp.name) / 'state')}):
            server = create_server(self.gateway)
        grants = {'bus-reader': {'providers': ['epri-service-bus']}}
        with TestClient(BearerMiddleware(server.streamable_http_app(), 'owner', 'manager', grants=grants), base_url='http://127.0.0.1:8000') as client:
            def call(token, method, params=None):
                return client.post('/mcp', headers={'Authorization':f'Bearer {token}', 'Accept':'application/json, text/event-stream'},
                    json={'jsonrpc':'2.0','id':1,'method':method, 'params':params or {}})
            for token, has_database in [('bus-reader',False), ('owner',True), ('bus-reader',False)]:
                response = call(token, 'tools/list')
                self.assertEqual(response.status_code, 200, response.text)
                names = {t['name'] for t in response.json()['result']['tools']}
                self.assertEqual('query_source_records' in names, has_database)
            denied = call('bus-reader', 'tools/call', {'name':'query_source_records','arguments':{'table':'main.EXAMPLE'}}).json()
            self.assertTrue(denied.get('error') or denied['result'].get('isError'), denied)
            discovered = call('bus-reader', 'tools/call', {'name':'discover_gateway','arguments':{}}).json()
            self.assertNotIn('query_source_records', json.dumps(discovered))
            resource = call('bus-reader', 'resources/read', {'uri':'gateway://contracts/query_source_records'}).json()
            self.assertIn('error', resource)
            self.assertEqual(call('invalid', 'tools/list').status_code, 401)
            self.assertEqual(client.post('/admin/toolsets',headers={'Authorization':'Bearer bus-reader'},json={'action':'catalog'}).status_code,401)
            self.assertEqual(client.post('/admin/toolsets',headers={'Authorization':'Bearer manager'},json={'action':'catalog'}).status_code,200)


class GrantConfigTests(unittest.TestCase):
    def test_invalid_grants_fail_closed(self):
        from data_gateway.provider_access import parse_grants
        for value in [[], {'': {'providers':['bus']}}, {'token':{}}, {'token':{'providers':[]}},
                      {'token':{'providers':['*']}}, {'token':{'providers':'bus'}},
                      {'token':{'providers':['bus'], 'admin':True}}]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_grants(value)

    def test_private_file_loading_and_missing_file_fail_closed(self):
        from data_gateway.server import BearerMiddleware
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.json'
            with patch.dict('os.environ', {'DATA_GATEWAY_ACCESS_FILE':str(path)}):
                with self.assertRaises(FileNotFoundError):
                    BearerMiddleware(None, 'owner')
                path.write_text(json.dumps({'scoped':{'providers':['epri-service-bus']}}))
                middleware = BearerMiddleware(None, 'owner')
                self.assertEqual(middleware.grants['scoped'].providers, frozenset({'epri-service-bus'}))

    def test_root_token_collision_is_rejected(self):
        from data_gateway.server import BearerMiddleware
        for token in ['reader', 'manager']:
            with self.assertRaises(ValueError):
                BearerMiddleware(None, 'reader', 'manager', grants={token:{'providers':['bus']}})



if __name__ == '__main__':
    unittest.main()

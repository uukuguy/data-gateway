import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from data_gateway.service import Gateway
from data_gateway.server import create_server


class GatewayContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        p=Path(self.tmp.name)/'config.json';p.write_text(json.dumps({'limits':{'cache_path':None}}))
        self.server=create_server(Gateway.from_file(p))

    def test_universal_discovery_matches_actual_tools_and_schema(self):
        async def run():
            tools={t.name:t for t in await self.server.list_tools()}
            self.assertIn('discover_gateway',tools)
            response=await self.server.call_tool('discover_gateway',{})
            data=response.structuredContent['data']
            self.assertEqual({t['name'] for t in data['tools']},set(tools))
            self.assertFalse(data['live_data_verified'])
            levels={item['name']:item['selection']['level'] for item in data['tools']}
            self.assertEqual(levels['discover_gateway'],'gateway')
            for absent in ('execute_data_query','execute_readonly_sql','search_data_catalog','find_business_objects'):
                self.assertNotIn(absent, tools)
            self.assertIn('grid-default', [item['id'] for item in data['tool_levels']['providers']])
            for name in tools:
                r=await self.server.call_tool('describe_gateway_contract',{'tool_name':name})
                c=r.structuredContent['data']
                self.assertEqual(c['input_schema'],tools[name].inputSchema)
                self.assertEqual(c['output_schema'],tools[name].outputSchema)
                self.assertEqual(c['concepts'], ['diagnostics', 'mcp_services']) if c.get('scope') == 'platform' else self.assertTrue(c['concepts'])
                self.assertEqual(c['name'],name)
        asyncio.run(run())

    def test_unconfigured_tool_contract_remains_discoverable(self):
        async def run():
            names={t.name for t in await self.server.list_tools()}
            self.assertNotIn('execute_readonly_sql', names)
            with self.assertRaisesRegex(Exception, 'Unknown or disabled tool'):
                await self.server.call_tool('describe_gateway_contract', {'tool_name': 'execute_readonly_sql'})
            r=await self.server.call_tool('describe_gateway_contract',{'concept':'tables'})
            self.assertNotIn('execute_readonly_sql', r.structuredContent['data']['available_tools'])
        asyncio.run(run())

    def test_guide_is_also_available_as_mcp_resource(self):
        async def run():
            resources=await self.server.list_resources()
            self.assertIn('gateway://guide',{str(r.uri) for r in resources})
            contents=await self.server.read_resource('gateway://guide')
            self.assertTrue(contents)
        asyncio.run(run())


class DatabaseContractTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        with sqlite3.connect(root/'data.sqlite') as c:
            c.executescript('CREATE TABLE objects(ID TEXT PRIMARY KEY, NAME TEXT); INSERT INTO objects VALUES ("1","A"),("2","B");')
        database={'driver':'sqlite','source_id':'fixture','data_path':'data.sqlite','schemas':['main']}
        from tests.binding_fixture import write_saved_binding
        write_saved_binding(root, database)
        config=root/'config.json';config.write_text(json.dumps({'data_backend':'database','limits':{'cache_path':None},
            'database':database}))
        self.gateway=Gateway.from_file(config)
        from unittest.mock import patch
        self._state=patch.dict('os.environ',{'DATA_GATEWAY_STATE_DIR':str(root/'state')})
        self._state.start();self.addCleanup(self._state.stop)
        self.server=create_server(self.gateway)

    def test_all_published_contracts_and_schemas_are_self_contained(self):
        import jsonschema
        async def run():
            tools={t.name:t for t in await self.server.list_tools()}
            response=await self.server.call_tool('discover_gateway',{})
            data=response.structuredContent['data']
            self.assertEqual({r['name'] for r in data['tools']},set(tools))
            levels={item['name']:item['selection']['level'] for item in data['tools']}
            self.assertEqual(levels['execute_data_query'],'provider_fallback')
            self.assertEqual(levels['execute_readonly_sql'],'provider_fallback')
            self.assertEqual(levels['search_data_catalog'],'provider_global')
            self.assertEqual(levels['find_business_objects'],'business')
            provider=next(item for item in data['tool_levels']['providers'] if item['id']=='grid-default')
            self.assertEqual(provider['preference'], ['business','provider_global','provider_fallback'])
            self.assertEqual([item['order'] for item in provider['fallback']], [1, 2])
            described=await self.server.call_tool('describe_gateway_contract',{'tool_name':'execute_data_query'})
            self.assertEqual(described.structuredContent['data']['selection']['level'],'provider_fallback')
            self.assertEqual(described.structuredContent['data']['selection']['fallback_order'], 1)
            for item in data['tools']:
                r=await self.server.call_tool(**{'name':item['contract']['tool'],'arguments':item['contract']['arguments']})
                contract=r.structuredContent['data']
                self.assertEqual(contract['input_schema'],tools[item['name']].inputSchema)
                self.assertEqual(contract['output_schema'],tools[item['name']].outputSchema)
                self.assertEqual(set(contract['semantic_contracts']), {'diagnostics', 'mcp_services'}) if contract.get('scope') == 'platform' else self.assertTrue(contract['semantic_contracts'])
                for b in contract['input_bindings'].values():
                    self.assertTrue(all(x['tool'] in tools for x in b['candidates']))
            for schema in data['schemas']:
                r=await self.server.call_tool(schema['contract']['tool'],schema['contract']['arguments'])
                jsonschema.Draft202012Validator.check_schema(r.structuredContent['data']['json_schema'])
        asyncio.run(run())

    def test_pagination_action_preserves_request_and_is_executable(self):
        import jsonschema
        async def run():
            r=await self.server.call_tool('query_source_records',{'table':'main.objects','columns':['ID','NAME'],'limit':1})
            self.assertFalse(r.isError)
            action=r.structuredContent['provenance']['agent_guidance']['next_actions'][0]
            self.assertEqual(action['arguments']['columns'],['ID','NAME'])
            tools={t.name:t for t in await self.server.list_tools()}
            jsonschema.validate(action['arguments'],tools[action['tool']].inputSchema)
            next_page=await self.server.call_tool(action['tool'],action['arguments'])
            self.assertFalse(next_page.isError)
            self.assertNotEqual(r.structuredContent['data']['rows'],next_page.structuredContent['data']['rows'])
        asyncio.run(run())

    def test_source_payload_cannot_promote_arbitrary_next_actions(self):
        from data_gateway.gateway_contracts import GatewayContracts
        from data_gateway.tool_profiles import publication
        service=GatewayContracts(asyncio.run(self.server.list_tools()),publication(self.gateway))
        response={'status':'ok','data':{'next_action':{'tool':'execute_readonly_sql','arguments':{'sql':'SELECT 1','tables':{}}}}}
        self.assertEqual(service.guidance('query_source_records',{},response)['next_actions'],[])
        identity=service.describe(concept='identity');self.assertIn('source_instance',identity['must_match'])
        quality=service.describe(concept='quality');self.assertIn('partial',quality['status'])
        with self.assertRaises(ValueError):service.describe(tool_name='list_source_tables',schema_ref='object-ref')

    def test_business_value_error_uses_structured_envelope_and_guidance(self):
        async def run():
            r=await self.server.call_tool('get_business_object',{'object_ref':{'source_instance':'wrong','object_type':'grid','object_id':'1'}})
            self.assertTrue(r.isError)
            self.assertEqual(r.structuredContent['gaps'][0]['reason'],'invalid_arguments')
            self.assertEqual(r.structuredContent['provenance']['agent_guidance']['next_actions'],[])
        asyncio.run(run())

    def test_published_model_schema_fragment_is_small_and_valid(self):
        import jsonschema
        from data_gateway.gateway_contracts import GatewayContracts
        from data_gateway.tool_profiles import publication
        from unittest.mock import patch
        profile=publication(self.gateway)
        tools=asyncio.run(self.server.list_tools())
        service=GatewayContracts(tools,profile)
        with patch.object(service,'concepts',return_value=['models']):
            whole=service.describe(schema_ref='electrical-view-v2')['json_schema']
            fragment=service.describe(schema_ref='electrical-view-v2',record_type='summary_edge')['json_schema']
        self.assertLess(len(json.dumps(fragment)),len(json.dumps(whole))/2)
        jsonschema.Draft202012Validator.check_schema(fragment)
        with self.assertRaises(jsonschema.ValidationError):jsonschema.validate({'id':'not-enough'},fragment)

    def test_errors_explain_repair_and_unknown_failures_keep_trace(self):
        from unittest.mock import patch
        from data_gateway.measurement import SourceError
        async def run():
            for exc,code,policy in [(ValueError('unknown column FIELD'), 'invalid_arguments','after_correction'),
                                    (SourceError('query_timeout','query exceeded budget'),'query_timeout','after_correction'),
                                    (RuntimeError('private driver details'),'internal_error','operator_required')]:
                with patch.object(self.gateway,'query_source_records',side_effect=exc):
                    r=await self.server.call_tool('query_source_records',{'table':'main.objects'})
                body=r.structuredContent
                self.assertTrue(r.isError)
                self.assertEqual(body['gaps'][0]['reason'],code)
                self.assertTrue(body['provenance']['request_id'])
                recovery=body['provenance']['agent_guidance']['recovery']
                self.assertEqual(recovery[0]['retry_policy'],policy)
                self.assertTrue(recovery[0]['instruction'])
                self.assertNotIn('private driver details',json.dumps(body))
                for action in body['provenance']['agent_guidance']['recovery_actions']:
                    follow=await self.server.call_tool(action['tool'],action['arguments'])
                    self.assertFalse(follow.isError)
        asyncio.run(run())

    def test_packaged_model_schemas_match_exported_reference(self):
        from data_gateway.gateway_contracts import SCHEMA_DIR
        root=Path(__file__).resolve().parents[1]
        for version in ('v1','v2'):
            self.assertEqual(json.loads((SCHEMA_DIR/f'electrical-view-{version}.json').read_text()),
                             json.loads((root/f'docs/api/gateway-electrical-view-{version}.schema.json').read_text()))

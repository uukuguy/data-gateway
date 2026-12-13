import asyncio
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import httpx
from jsonschema import Draft202012Validator

class ProtocolTests(unittest.TestCase):
    def test_provider_namespace(self):
        from epri_query.server import create_app
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'data.sqlite'
            path.touch()
            config = dict(driver='sqlite', data_path=str(path), source_id='synthetic',
                          schemas=['main'], allowed_tables=['main.example'])
            for invalid in ('', 'wrong:id', 'x' * 65, None):
                with self.subTest(provider_id=invalid), self.assertRaises(ValueError):
                    create_app(dict(config, provider_id=invalid), 'a' * 32)
            _, server = create_app(dict(config, provider_id='secondary_2'), 'a' * 32)
            resource = asyncio.run(server.read_resource('data-gateway://toolsets'))
            descriptor = json.loads(resource[0].content)
            self.assertEqual(descriptor['provider_id'], 'secondary_2')
            self.assertTrue(descriptor['toolsets'])
            for group in descriptor['toolsets']:
                self.assertEqual(group['registration_id'], 'secondary_2:' + group['id'])

    def test_schemas_auth_and_dispatch(self):
        self.assertIsNotNone(importlib.util.find_spec('epri_query.server'),'MCP server entrypoint must exist')
        from epri_query.server import create_app
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'data.sqlite'
            with sqlite3.connect(path) as db:db.execute('CREATE TABLE example(ID INTEGER PRIMARY KEY, start_date DATE, end_date TIMESTAMP)')
            config={'driver':'sqlite','data_path':str(path),'source_id':'synthetic','schemas':['main'],'allowed_tables':['main.example']}
            app,server=create_app(config,'a'*32)
            async def check():
                definitions=await server.list_tools()
                for tool in definitions:
                    hints = tool.meta['data-gateway/capability']['semantics']
                    self.assertTrue(hints['search_aliases'])
                    self.assertTrue(hints['applicable_questions'])
                    for key in ('prerequisites', 'out_of_scope'):
                        self.assertEqual(len(hints[key]), 1)
                        self.assertTrue(0 < len(hints[key][0]) <= 128)
                    self.assertLessEqual(len(hints['search_aliases']), 6)
                self.assertEqual([t.name for t in definitions if t.meta.get('data-gateway/discovery-entry') is True], ['describe_service'])
                self.assertEqual([t.name for t in definitions if t.meta.get('data-gateway/discovery-role') == 'source-description/1'], ['describe_service'])
                resource = await server.read_resource('data-gateway://toolsets')
                descriptor = json.loads(resource[0].content)
                self.assertEqual(descriptor['provider_id'], 'epri-query')
                self.assertTrue(all(g['title'] != g['id'] and any('\u4e00' <= c <= '\u9fff' for c in g['description']) for g in descriptor['toolsets']))
                self.assertTrue(all(t['level'] in {'business', 'provider_global', 'provider_fallback'} for group in descriptor['toolsets'] for t in group['tools']))
                self.assertEqual(len(definitions),5)
                request_schema=next(t.inputSchema for t in definitions if t.name=='prepare_data_query')
                self.assertTrue(request_schema.get('$defs'), 'Query schema must describe nested fields, not an opaque object')
                published = {t.name for t in definitions}
                for tool in definitions:
                    companions = tool.meta.get('data-gateway/companion-tools', [])
                    self.assertTrue(set(companions) <= published - {tool.name})
                    if tool.name == 'execute_data_query':
                        self.assertEqual(companions, ['prepare_data_query', 'describe_service'])
                    if tool.name != 'describe_service':
                        self.assertIn('describe_service', companions)
                    role = tool.meta.get('data-gateway/operation-role')
                    if tool.name == 'describe_service':
                        self.assertIsNone(role)
                    else:
                        self.assertRegex(role, r'^[a-z-]+/1$')
                    props = tool.inputSchema['properties']
                    reads_source = tool.name not in {'describe_service', 'discover_region_scopes', 'resolve_region_scope'}
                    self.assertEqual('expected_source_revision' in props, reads_source)
                    self.assertNotIn('expected_source_revision', tool.inputSchema.get('required', []))
                    for field in ('expected_source_sha256', 'expected_service_sha256'):
                        self.assertEqual(field in props, tool.name != 'describe_service')
                        self.assertNotIn(field, tool.inputSchema.get('required', []))
                    if tool.name == 'describe_service':
                        self.assertNotIn('expected_data_environment', props)
                    else:
                        guard = props['expected_data_environment']
                        self.assertIn('live_production', str(guard))
                        self.assertNotIn('unknown', str(guard.get('anyOf', [])))
                        self.assertNotIn('expected_data_environment', tool.inputSchema.get('required', []))
                    self.assertIsNotNone(tool.outputSchema)
                    self.assertTrue(tool.annotations.readOnlyHint)
                    Draft202012Validator.check_schema(tool.inputSchema)
                    Draft202012Validator.check_schema(tool.outputSchema)
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1') as client:
                    self.assertEqual((await client.post('/mcp',json={})).status_code,401)
                    self.assertEqual((await client.get('/health')).status_code,200)
                description = next(t for t in definitions if t.name == 'describe_data_table')
                self.assertIn('field_candidates', description.description)
                result = (await server.call_tool('describe_data_table', {'table': 'main.example'}))[1]
                Draft202012Validator(description.outputSchema).validate(result)
                hints = result['data']['field_candidates']
                self.assertEqual(hints['numeric'], {'status': 'primary_key', 'count': 1})
                self.assertEqual(hints['calendar'], {'status': 'multiple', 'count': 2})
                self.assertNotIn('field_matches', result['data'])
                self.assertIn('numeric_terms', description.inputSchema['properties'])
                args = {'table': 'main.example', 'calendar_terms': ['End', 'date'], 'include_foreign_keys': True}
                refined = (await server.call_tool('describe_data_table', args))[1]
                self.assertIn('foreign_keys', refined['data'])
                self.assertEqual(refined['data']['field_matches']['calendar'], dict(
                    status='unique', count=1, column='end_date', matched_on=['column_name', 'column_name']))
                self.assertFalse(hints['business_semantics_verified'])
                context = refined['data']['field_context_sha256']
                guarded = dict(table='main.example', columns=['t.end_date'], expected_field_context_sha256=context)
                plan = (await server.call_tool('prepare_data_query', {'request':guarded}))[1]['data']
                self.assertEqual(plan['field_context_sha256'],context)
                refused = (await server.call_tool('execute_data_query', {'request': guarded}))[1]
                self.assertEqual(refused['error']['reason'],'query_ref_required')
                checked = (await server.call_tool('execute_data_query', {'request': guarded,'expected_query_ref':plan['query_ref']}))[1]
                self.assertEqual(checked['data']['field_context_sha256'],context)
                response=await server.call_tool('execute_data_query',{'request':{'table':'main.example','columns':['t.ID']}})
                structured=response[1]
                self.assertEqual(structured['status'],'ok',structured)
                schema=next(t.outputSchema for t in definitions if t.name=='execute_data_query')
                Draft202012Validator(schema).validate(structured)
            asyncio.run(check())

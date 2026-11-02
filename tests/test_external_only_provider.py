import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import anyio
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from data_gateway.contracts import result
from data_gateway.mcp_provider import MCPProviderAdapter,MCPReadBinding,tool_schema_fingerprint
from data_gateway.providers import ProviderDescriptor
from data_gateway.service import Gateway
from data_gateway.server import create_server
from data_gateway.tool_profiles import publication


class ExternalOnlyProviderTests(unittest.TestCase):
    def test_external_mcp_records_need_no_database_or_new_client_tool_schema(self):
        upstream=FastMCP('synthetic-external-only')
        @upstream.tool(annotations=types.ToolAnnotations(readOnlyHint=True))
        def native_records(code:str)->dict[str,str]:return {'code':code}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);config=root/'gateway.json'
            config.write_text(json.dumps({'limits':{'cache_path':None}}))
            gateway=Gateway.from_file(config)
            self.assertIsNone(gateway.database)
            original=publication(gateway)
            self.assertEqual(original['tool_availability']['query_source_records']['status'],'not_configured')
            async def main():
                with patch.dict('os.environ',{'DATA_GATEWAY_DIAGNOSTICS_PATH':str(root/'baseline.jsonl')}):baseline=create_server(gateway)
                try:schemas={t.name:(t.inputSchema,t.outputSchema) for t in await baseline.list_tools()}
                finally:baseline.diagnostics.close()
                async with create_connected_server_and_client_session(upstream) as session:
                    tool=(await session.list_tools()).tools[0]
                    adapter=await MCPProviderAdapter.bind(session,[MCPReadBinding('records.query','native_records',tool_schema_fingerprint(tool),lambda a:{'code':a['table']},lambda n:result('ok',{'rows':[n.structuredContent]}))])
                    gateway.providers.register(ProviderDescriptor('external','Fixture','external','mcp'),adapter.operations())
                    gateway.record_provider_id='external'
                    profile=publication(gateway)
                    self.assertEqual(profile['tool_availability']['query_source_records']['status'],'configured')
                    self.assertNotIn('query_source_records',original['published_tools'])
                    self.assertIn('query_source_records',profile['published_tools'])
                    self.assertNotIn('list_object_metrics',profile['published_tools'])
                    with patch.dict('os.environ',{'DATA_GATEWAY_DIAGNOSTICS_PATH':str(root/'calls.jsonl')}):server=create_server(gateway)
                    try:
                        current={t.name:(t.inputSchema,t.outputSchema) for t in await server.list_tools()}
                        self.assertTrue(set(schemas) <= set(current))
                        for name,schema in schemas.items():self.assertEqual(current[name],schema)
                        with patch('sqlite3.connect',side_effect=AssertionError('No local database may be opened')):
                            response=await server.call_tool('query_source_records',{'table':'SYN'})
                        self.assertEqual(response.structuredContent['status'],'ok')
                        self.assertEqual(response.structuredContent['provenance']['provider']['provider_id'],'external')
                    finally:server.diagnostics.close()
            anyio.run(main)

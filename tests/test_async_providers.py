import unittest
import anyio
from data_gateway.contracts import result
from data_gateway.providers import ProviderDescriptor,ProviderRegistry
from data_gateway.measurement import SourceError
from data_gateway.diagnostics import current_trace, Diagnostics
from pathlib import Path
import tempfile


class AsyncProviderTests(unittest.TestCase):
    def test_async_adapter_uses_same_binding_result_and_trace(self):
        registry=ProviderRegistry()
        observed=[]
        async def read(object_id):
            await anyio.sleep(0)
            observed.append(current_trace())
            return result('partial',{'object_id':object_id})
        registry.register(ProviderDescriptor('fake-mcp','Fixture','synthetic','mcp'),{'series.query':read})
        async def main(sink):
            with sink.call('query_database_series',{'task_id':'summer','run_id':'r1'}) as trace:
                response=await registry.execute_async('fake-mcp','series.query',timeout=1,limiter=anyio.CapacityLimiter(1),object_id='fixture')
                sink.finish(trace,response['status'])
            self.assertEqual(response['status'],'partial')
            self.assertEqual(response['data']['object_id'],'fixture')
            self.assertEqual(response['provenance']['provider']['channel'],'mcp')
            self.assertEqual(observed[0]['task_id'],'summer')
            self.assertEqual(observed[0]['stage'],'provider.execute')
        with tempfile.TemporaryDirectory() as directory:
            sink=Diagnostics(Path(directory)/'calls.jsonl')
            try:anyio.run(main,sink)
            finally:sink.close()

    def test_async_timeout_closes_adapter_without_fallback(self):
        registry=ProviderRegistry();closed=[];fallback=[]
        async def read():
            try:await anyio.sleep(60)
            finally:closed.append(True)
        registry.register(ProviderDescriptor('fake','Fixture','synthetic','service_bus'),{'read':read})
        registry.register(ProviderDescriptor('other','Other','synthetic','database'),{'read':lambda:fallback.append(True)})
        async def main():
            limiter=anyio.CapacityLimiter(1)
            with self.assertRaises(SourceError) as error:
                await registry.execute_async('fake','read',timeout=.02,limiter=limiter)
            self.assertEqual(error.exception.reason,'query_timeout')
            self.assertEqual(limiter.borrowed_tokens,0)
            self.assertEqual(closed,[True]);self.assertFalse(fallback)
        anyio.run(main)

    def test_async_user_cancel_propagates_and_cleans_up(self):
        registry=ProviderRegistry();started=anyio.Event();closed=[]
        async def read():
            try:
                started.set()
                await anyio.sleep(60)
            finally:closed.append(True)
        registry.register(ProviderDescriptor('fake','Fixture','synthetic','mcp'),{'read':read})
        async def main():
            limiter=anyio.CapacityLimiter(1)
            async def invoke():
                await registry.execute_async('fake','read',timeout=5,limiter=limiter)
            async with anyio.create_task_group() as group:
                group.start_soon(invoke)
                await started.wait()
                group.cancel_scope.cancel()
            self.assertEqual(closed,[True])
            self.assertEqual(limiter.borrowed_tokens,0)
        anyio.run(main)

    def test_existing_mcp_tool_dispatches_async_adapter_without_schema_change(self):
        import json
        import sqlite3
        from unittest.mock import patch
        from data_gateway.service import Gateway
        from data_gateway.server import create_server
        from data_gateway.execution_budget import remaining_timeout
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with sqlite3.connect(root/'fixture.sqlite') as db:db.execute('CREATE TABLE fixture(id TEXT)')
            database={'driver':'sqlite','data_path':'fixture.sqlite','origin':'synthetic','source_id':'fixture','schemas':['main']}
            from tests.binding_fixture import write_saved_binding
            write_saved_binding(root, database)
            (root/'gateway.json').write_text(json.dumps({'data_backend':'database','database':database,'limits':{'cache_path':None}}))
            gateway=Gateway.from_file(root/'gateway.json')
            observed=[]
            async def read(**arguments):
                observed.append((arguments,remaining_timeout(999)))
                return result('ok',{'rows':[{'id':'synthetic'}]})
            gateway.providers.register(ProviderDescriptor('fake-mcp','Fixture','synthetic','mcp'),{'records.query':read})
            gateway.record_provider_id='fake-mcp'
            with patch.dict('os.environ',{'DATA_GATEWAY_DIAGNOSTICS_PATH':str(root/'trace.jsonl'),'DATA_GATEWAY_STATE_DIR':str(root/'state')}):
                server=create_server(gateway)
            async def main():
                with patch.object(gateway.database,'query_records',side_effect=AssertionError('must not fall back to database')):
                    response=await server.call_tool('query_source_records',{'table':'fixture'})
                if getattr(response,'structuredContent',None) is not None:payload=response.structuredContent
                elif isinstance(response,tuple):payload=response[1]
                elif isinstance(response,dict):payload=response
                else:payload=json.loads(response[0].text)
                self.assertEqual(payload['status'],'ok')
                self.assertEqual(payload['provenance']['provider']['provider_id'],'fake-mcp')
                self.assertEqual(observed[0][0]['table'],'fixture')
                self.assertGreater(observed[0][1],0)
                self.assertLessEqual(observed[0][1],gateway.limits.max_query_seconds)
            try:anyio.run(main)
            finally:server.diagnostics.close()

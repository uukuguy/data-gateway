import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from data_gateway.diagnostics import Diagnostics, current_trace

class DiagnosticsTests(unittest.TestCase):
    def test_concurrent_task_chains_and_redaction(self):
        with tempfile.TemporaryDirectory() as root:
            d = Diagnostics(Path(root) / 'calls.jsonl')
            async def run(task):
                with d.call('query', {'task_id': task, 'run_id': 'round1'}) as trace:
                    await asyncio.sleep(0)
                    self.assertEqual(current_trace()['task_id'], task)
                    d.finish(trace, 'ok')
            async def all_calls():
                await asyncio.gather(run('summer1'), run('summer2'))
            asyncio.run(all_calls())
            rows = [json.loads(x) for x in d.path.read_text().splitlines()]
            self.assertEqual(len(rows), 4)
            self.assertEqual(len({r['request_id'] for r in rows}), 2)
            self.assertEqual({r['task_id'] for r in rows}, {'summer1', 'summer2'})
            self.assertEqual(current_trace(), {})

    def test_exception_and_invalid_identifiers(self):
        with tempfile.TemporaryDirectory() as root:
            d = Diagnostics(Path(root) / 'calls.jsonl')
            with self.assertRaises(ValueError):
                with d.call('query', {'task_id': 'Bearer secret\n'}):
                    raise ValueError('password=secret')
            text = d.path.read_text()
            self.assertNotIn('secret', text)
            row = json.loads(text.splitlines()[-1])
            self.assertEqual(row['status'], 'failed')
            self.assertEqual(row['chain_scope'], 'gateway_only')

    def test_mcp_self_description_and_response_identity(self):
        from data_gateway.diagnostic_mcp import DiagnosticFastMCP
        from data_gateway.contracts import result
        from data_gateway.gateway_semantics import CONCEPTS, concepts_for
        from unittest.mock import patch
        from types import SimpleNamespace
        from mcp.types import CallToolResult
        with tempfile.TemporaryDirectory() as root:
            with patch.dict('os.environ', {'DATA_GATEWAY_DIAGNOSTICS_PATH': str(Path(root)/'calls.jsonl')}):
                mcp = DiagnosticFastMCP('test')
            @mcp.tool()
            def sample():
                return result('ok', current_trace())
            meta = SimpleNamespace(model_dump=lambda: {'gateway/diagnostics': {'task_id':'summer', 'run_id':'r1'}})
            context = SimpleNamespace(request_context=SimpleNamespace(meta=meta))
            # Supply the transport context to the wrapper; manager receives the real FastMCP context.
            original = mcp.get_context
            count = 0
            def get_context():
                nonlocal count
                count += 1
                return context if count == 1 else original()
            with patch.object(mcp, 'get_context', side_effect=get_context):
                asyncio.run(mcp.call_tool('sample', {}))
            rows = [json.loads(x) for x in mcp.diagnostics.path.read_text().splitlines()]
            self.assertEqual(rows[0]['task_id'], 'summer')
            self.assertEqual(rows[-1]['status'], 'ok')
            self.assertIn('diagnostics', concepts_for('discover_gateway'))
            self.assertIn('_meta', CONCEPTS['diagnostics']['transport'])
            mcp.diagnostics.close()

    def test_rotation_is_bounded_and_write_failure_is_nonfatal(self):
        with tempfile.TemporaryDirectory() as root:
            d = Diagnostics(Path(root)/'calls.jsonl', max_bytes=300, backups=2)
            for _ in range(10):
                with d.call('sample') as trace:
                    d.finish(trace, 'ok')
            self.assertLessEqual(len(list(Path(root).glob('calls.jsonl*'))), 3)
            d.close()
            blocked = Path(root)/'file'
            blocked.write_text('not a directory')
            unavailable = Diagnostics(blocked/'calls.jsonl')
            with unavailable.call('sample') as trace:
                unavailable.finish(trace, 'ok')
            self.assertEqual(unavailable.write_failures, 1)

    def test_database_spans_use_parent_and_do_not_store_sql(self):
        import sqlite3
        from data_gateway.database.drivers import DBAPISession
        with tempfile.TemporaryDirectory() as root:
            d = Diagnostics(Path(root)/'calls.jsonl')
            connection = sqlite3.connect(':memory:')
            try:
                with d.call('query', {'task_id':'summer', 'run_id':'r2'}) as trace:
                    rows = DBAPISession(connection).read("SELECT 'private-value' AS value")
                    d.finish(trace, 'ok')
                text = d.path.read_text()
                self.assertNotIn('private-value', text)
                spans = [json.loads(x) for x in text.splitlines() if json.loads(x).get('stage')=='database.read']
                self.assertEqual(len(spans), 2)
                self.assertEqual(spans[-1]['parent_span_id'], trace['span_id'])
                self.assertEqual(spans[-1]['row_count'], 1)
            finally:
                connection.close()
                d.close()


    def test_business_error_is_not_logged_as_protocol_success(self):
        from unittest.mock import patch
        from data_gateway.diagnostic_mcp import DiagnosticFastMCP
        from data_gateway.contracts import result, gap
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'calls.jsonl'
            with patch.dict('os.environ', {'DATA_GATEWAY_DIAGNOSTICS_PATH':str(path)}):
                mcp=DiagnosticFastMCP('fixture')
            @mcp.tool()
            def sample() -> dict:
                return result('error',gaps=[gap('query_timeout','synthetic timeout')])
            asyncio.run(mcp.call_tool('sample',{}))
            mcp.diagnostics.close()
            end=json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(end['status'],'error')
            self.assertEqual(end['error_code'],'query_timeout')

    def test_tool_execute_span_keeps_business_status(self):
        from data_gateway.diagnostics import Diagnostics, span
        from data_gateway.toolset_runtime import record_business_status
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Diagnostics(Path(root)/'calls.jsonl')
            try:
                with diagnostics.call('execute_readonly_sql', {'task_id':'summer', 'run_id':'r1'}) as trace:
                    with span('tool.execute') as observation:
                        record_business_status(observation, {'status':'error', 'gaps':[{'reason':'query_timeout'}]})
                    diagnostics.finish(trace, 'error', error_code='query_timeout')
                finished = [json.loads(line) for line in diagnostics.path.read_text().splitlines()
                            if json.loads(line).get('event')=='finished']
                inner = next(row for row in finished if row.get('stage')=='tool.execute')
                outer = next(row for row in finished if not row.get('stage'))
                self.assertEqual(inner['status'], 'error')
                self.assertEqual(inner['error_code'], 'query_timeout')
                self.assertEqual(outer['status'], 'error')
                self.assertEqual(inner['parent_span_id'], trace['span_id'])
            finally:
                diagnostics.close()

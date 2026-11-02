import unittest
from data_gateway.diagnostic_summary import summarize


class DiagnosticSummaryTests(unittest.TestCase):
    def test_nested_timings_are_not_added_to_tool_elapsed(self):
        rows = [
            dict(request_id='a',span_id='root',event='finished',tool='query',status='error',elapsed_ms=100),
            dict(request_id='a',span_id='budget',parent_span_id='root',event='finished',stage='execution.budget',status='failed',error_code='query_timeout',elapsed_ms=90,queue_wait_ms=20,worker_started=True),
            dict(request_id='a',span_id='provider',parent_span_id='budget',event='finished',stage='provider.execute',status='failed',error_code='query_timeout',elapsed_ms=70,provider_id='fixture'),
            dict(request_id='a',span_id='db',parent_span_id='provider',event='finished',stage='database.read',status='failed',elapsed_ms=60),
        ]
        result = summarize(rows)
        self.assertEqual(result['tool_calls'],1)
        self.assertEqual(result['timeout_calls'],1)
        self.assertEqual(result['slowest_calls'][0]['elapsed_ms'],100)
        self.assertEqual(result['slowest_calls'][0]['queue_wait_ms'],20)
        self.assertEqual(result['slowest_calls'][0]['database_read_ms'],60)
        self.assertNotIn('total_task_duration_ms',result)

    def test_incomplete_and_orphan_spans_are_explicit(self):
        result=summarize([
            dict(request_id='a',span_id='root',event='started',tool='query'),
            dict(request_id='b',span_id='child',stage='provider.execute',event='finished',status='cancelled',error_code='request_cancelled'),
        ],limit_reached=True)
        self.assertEqual(result['incomplete_calls'],1)
        self.assertEqual(result['orphan_requests'],1)
        self.assertEqual(result['cancelled_calls'],1)
        self.assertTrue(result['observation_incomplete'])

    def test_repeat_events_merge_and_payload_is_not_copied(self):
        result=summarize([
            dict(request_id='a',span_id='root',event='started',tool='query',payload='private'),
            dict(request_id='a',span_id='root',event='finished',tool='query',status='ok',elapsed_ms=1),
        ])
        self.assertEqual(result['tool_calls'],1)
        self.assertEqual(result['incomplete_calls'],0)
        self.assertNotIn('private',str(result))

    def test_cli_summary_reads_only_selected_task_and_run(self):
        import json
        from pathlib import Path
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'synthetic.jsonl'
            rows=[dict(task_id='summer',run_id='r1',request_id='one',span_id='one',event='finished',status='ok',elapsed_ms=12,at='2026-10-28T00:00:00Z',tool='query'),
                  dict(task_id='summer',run_id='r2',request_id='two',span_id='two',event='finished',status='ok',elapsed_ms=999,at='2026-10-28T00:00:01Z',tool='query')]
            path.write_text('malformed\n[]\n'+'\n'.join(json.dumps(r) for r in rows))
            output=subprocess.check_output([sys.executable,'-m','data_gateway.diagnostics','--path',str(path),'--task-id','summer','--run-id','r1','--summary-only'],text=True)
            report=json.loads(output)
            self.assertEqual(report['summary']['tool_calls'],1)
            self.assertEqual(report['summary']['slowest_calls'][0]['request_id'],'one')
            self.assertNotIn('calls',report)

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from starlette.testclient import TestClient


class DiagnosticReaderTests(unittest.TestCase):
    def test_selected_run_and_recent_tasks_are_bounded(self):
        from data_gateway.diagnostic_reader import read_diagnostics
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'calls.jsonl'
            rows=[{'task_id':'summer','run_id':run,'request_id':run,'span_id':run,'tool':'query','event':'finished','status':'ok','elapsed_ms':10,'at':run,'payload':'do-not-copy'} for run in ['r1','r2']]
            path.write_text('\n'.join(json.dumps(r) for r in rows))
            report=read_diagnostics(path,'summer','r1')
            self.assertEqual(report['summary']['tool_calls'],1)
            self.assertEqual(report['summary']['slowest_calls'][0]['request_id'],'r1')
            self.assertEqual(len(report['recent_tasks']),2)
            self.assertNotIn('do-not-copy',str(report))
            self.assertEqual(read_diagnostics(path,max_events=1)['retention_limited'],True)

    def test_missing_log_and_partial_tail_are_explicit(self):
        from data_gateway.diagnostic_reader import read_diagnostics
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'calls.jsonl'
            self.assertEqual(read_diagnostics(path)['status'],'not_observed')
            path.write_text('x'*100+'\n'+json.dumps({'task_id':'test','request_id':'1','span_id':'1','event':'started'})+'\n')
            report=read_diagnostics(path,max_file_bytes=90)
            self.assertTrue(report['retention_limited'])

    def test_api_uses_configured_log_only_and_validates_ids(self):
        from data_gateway.task_ui import create_task_app
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'calls.jsonl'
            path.write_text(json.dumps({'task_id':'test','run_id':'r1','request_id':'1','span_id':'1','tool':'query','event':'finished','status':'ok','elapsed_ms':1})+'\n')
            with patch.dict('os.environ', {'DATA_GATEWAY_DIAGNOSTICS_PATH':str(path)}):
                app=create_task_app('unused.json','http://127.0.0.1:1/mcp',root/'runs',root/'presets')
            with TestClient(app) as client:
                self.assertEqual(client.get('/diagnostics').status_code,200)
                response=client.get('/api/diagnostics?task_id=test&run_id=r1')
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json()['summary']['tool_calls'],1)
                self.assertNotIn(str(path),response.text)
                self.assertEqual(client.get('/api/diagnostics?task_id=../secret').status_code,400)
                self.assertEqual(client.get('/api/diagnostics?path=/etc/passwd').status_code,400)

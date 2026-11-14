import json
from pathlib import Path
import subprocess
import os
import socket
import time
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/validate_gateway.py'


class ValidationTests(unittest.TestCase):
    def test_mcp_driver_exports_six_tools_and_no_false_business_claim(self):
        self.assertTrue(SCRIPT.exists(), 'validation driver is not implemented')
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            run = subprocess.run([sys.executable, str(SCRIPT), '--scenario', str(ROOT / 'examples/validation/synthetic.json'),
                                  '--output-dir', directory], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            facts = json.loads((output / 'facts.json').read_text())
            evidence = json.loads((output / 'evidence.json').read_text())
            self.assertEqual(facts['pipeline_status'], 'passed')
            self.assertEqual(facts['origins'], ['synthetic'])
            self.assertEqual(facts['statistics']['count'], 192)
            self.assertEqual(facts['statistics']['max']['value'], 119)
            self.assertEqual(facts['statistics']['min']['value'], 100)
            self.assertEqual(facts['statistics']['mean'], 109.25)
            self.assertEqual(len({c['tool'] for c in evidence['calls']}), 6)
            self.assertTrue(all('input_schema_valid' in c and 'output_schema_valid' in c for c in evidence['calls']))
            self.assertIn('capstone', (output / 'report.md').read_text())
            self.assertIn('synthetic', (output / 'series.svg').read_text())
            self.assertTrue(all(c['response']['status'] == 'ok' for c in evidence['calls']))
            self.assertEqual(facts['checks']['statistics_within_series_range'], True)

    def test_summer_statistics_batch_reuses_cache_and_keeps_missing_period(self):
        self.assertTrue(SCRIPT.exists())
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, str(SCRIPT), '--scenario', str(ROOT / 'examples/validation/summer-statistics-synthetic.json'),
                                  '--output-dir', directory], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            facts = json.loads((Path(directory) / 'facts.json').read_text())
            self.assertEqual(facts['pipeline_status'], 'passed_with_gaps')
            load, energy, comparison = [item['result'] for item in facts['batch_statistics']]
            self.assertEqual(load['data']['summary']['max']['value'], 119)
            self.assertEqual(load['data']['summary']['above_days'], 2)
            self.assertEqual(energy['data']['summary']['sum'], 5181)
            self.assertEqual([p['statistics']['sum'] for p in energy['data']['points']], [2590, 2591])
            self.assertEqual(comparison['status'], 'unavailable')
            self.assertEqual(facts['batch_cache_hits'], [True, True, False])

    def test_validation_driver_can_use_local_http_mcp(self):
        import httpx
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = reservation.getsockname()[1]
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile(mode='w+') as log:
            process = subprocess.Popen([sys.executable, '-m', 'data_gateway', '--config', str(ROOT / 'examples/synthetic/gateway.json'),
                                        '--transport', 'streamable-http', '--port', str(port)],
                                       env={**os.environ, 'DATA_GATEWAY_TOKEN': 'validation-test-token'}, stdout=log, stderr=log)
            try:
                with httpx.Client(trust_env=False) as client:
                    for _ in range(60):
                        try:
                            if client.get(f'http://127.0.0.1:{port}/health').status_code == 200:
                                break
                        except httpx.ConnectError:
                            pass
                        if process.poll() is not None:
                            log.seek(0)
                            self.fail(log.read())
                        time.sleep(0.05)
                    else:
                        self.fail('Local test MCP did not start')
                run = subprocess.run([sys.executable, str(SCRIPT), '--scenario', str(ROOT / 'examples/validation/summer-statistics-synthetic.json'),
                                      '--mcp-url', f'http://127.0.0.1:{port}/mcp', '--output-dir', directory],
                                     env={**os.environ, 'DATA_GATEWAY_TOKEN': 'validation-test-token'},
                                     capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stderr)
                facts = json.loads((Path(directory) / 'facts.json').read_text())
                self.assertTrue(facts['data_path_validated'])
                self.assertEqual(facts['batch_cache_hits'], [True, True, False])
                replay = subprocess.run([sys.executable, str(ROOT / 'scripts/validate_discovered_requests.py'),
                    '--mcp-url', f'http://127.0.0.1:{port}/mcp', '--requests-file',
                    str(ROOT / 'examples/validation/application-requests-synthetic.json'), '--output-dir', str(Path(directory) / 'replay')],
                    env={**os.environ, 'DATA_GATEWAY_TOKEN': 'validation-test-token'}, capture_output=True, text=True, timeout=30)
                self.assertEqual(replay.returncode, 0, replay.stderr + replay.stdout)
                replay_facts = json.loads((Path(directory) / 'replay/facts.json').read_text())
                self.assertEqual(replay_facts['construction_status'], 'ready')
                self.assertEqual([r['data_support'] for r in replay_facts['requests']],
                                 ['synthetic_only', 'synthetic_only', 'synthetic_only', 'unavailable'])
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

    def test_unknown_metadata_and_missing_data_still_complete_validation(self):
        self.assertTrue(SCRIPT.exists(), 'validation driver is not implemented')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'points.json').write_text(json.dumps([{'time': '2021-01-05T00:00:00+08:00', 'value': 10, 'valid': True}]))
            (root / 'gateway.json').write_text(json.dumps({'datasets': [{'id': 'unknown', 'object_name': '未知对象', 'indicator': '未知量测',
                'backend': 'local', 'origin': 'recorded_sample', 'path': 'points.json', 'step_minutes': 15}],
                'toolset_sources': ['python:data_gateway.grid_toolsets:load'] + [str(ROOT / 'src/data_gateway/assets/toolsets/examples' / ('local_' + name + '.json')) for name in ('catalog', 'series', 'snapshot')]}))
            scenario = {'gateway_config': 'gateway.json', 'label': '未知语义验证', 'data_ref': 'unknown', 'object_name': '未知对象',
                        'start_time': '2021-01-05T00:00:00+08:00', 'end_time': '2021-01-05T00:15:00+08:00'}
            (root / 'scenario.json').write_text(json.dumps(scenario))
            out = root / 'out'
            run = subprocess.run([sys.executable, str(SCRIPT), '--scenario', str(root / 'scenario.json'), '--output-dir', str(out)],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            facts = json.loads((out / 'facts.json').read_text())
            self.assertEqual(facts['pipeline_status'], 'passed_with_gaps')
            self.assertFalse(facts['semantics_confirmed'])
            self.assertIsNone(facts['unit'])
            report = (out / 'report.md').read_text()
            self.assertIn('未知', report)
            self.assertIn('metadata_unconfirmed', report)
            self.assertNotIn('最大负荷为', report)
            self.assertIn('unavailable', report)

    def test_source_failure_produces_failed_artifact_not_success(self):
        self.assertTrue(SCRIPT.exists(), 'validation driver is not implemented')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'gateway.json').write_text(json.dumps({'datasets': [{'id': 'broken', 'object_name': 'broken', 'indicator': 'unknown',
                 'backend': 'local', 'path': 'missing.json'}]}))
            (root / 'scenario.json').write_text(json.dumps({'gateway_config': 'gateway.json', 'label': 'failure', 'data_ref': 'broken',
                'object_name': 'broken', 'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-02T00:00:00+08:00'}))
            out = root / 'out'
            run = subprocess.run([sys.executable, str(SCRIPT), '--scenario', str(root / 'scenario.json'), '--output-dir', str(out)],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 1, run.stderr)
            facts = json.loads((out / 'facts.json').read_text())
            self.assertEqual(facts['pipeline_status'], 'failed')
            self.assertIsNone(facts['statistics'])
            self.assertEqual(facts['tool_statuses']['statistics'], 'error')


if __name__ == '__main__':
    unittest.main()

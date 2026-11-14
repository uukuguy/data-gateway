import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LocalClientTests(unittest.TestCase):
    def test_discover_is_a_real_mcp_client_and_saves_original_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            output, trace = Path(directory) / 'discovery.json', Path(directory) / 'trace.jsonl'
            run = subprocess.run([sys.executable, '-m', 'data_gateway.client', '--gateway-config',
                str(ROOT / 'examples/synthetic/gateway.json'), '--trace', str(trace), '--output', str(output),
                'discover', '--query', '负荷'], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            discovered = json.loads(output.read_text())
            names={t['name'] for t in discovered['tools']['tools']}
            # This fixture configures local datasets, so their discovery is usable.
            self.assertIn('find_operation_data',names)
            self.assertNotIn('discover_network_models',names)
            self.assertNotIn('discover_measurement_services',names)
            profile = discovered['capabilities']['structuredContent']['data']
            self.assertIn('find_operation_data', profile['configured_tools'])
            self.assertIn('get_operation_series', profile['configured_tools'])
            self.assertNotIn('discover_measurement_services', profile['configured_tools'])
            self.assertEqual(discovered['discovery_tool'], 'find_operation_data')
            events = [json.loads(line) for line in trace.read_text().splitlines()]
            self.assertEqual([e['method'] for e in events], ['tools/list', 'tools/call', 'tools/call'])
            self.assertEqual(events[2]['params']['name'], 'find_operation_data')

    def test_json_lines_session_keeps_working_after_bad_command(self):
        messages = [{'id': 1, 'method': 'tools/list'}, {'id': 2, 'method': 'unsupported'},
                    {'id': 3, 'method': 'tools/call', 'params': {'name': 'resolve_region_scope', 'arguments': {'scope': '南三区'}}}]
        run = subprocess.run([sys.executable, '-m', 'data_gateway.client', '--gateway-config',
            str(ROOT / 'examples/synthetic/gateway.json'), 'session'], input=''.join(json.dumps(m) + '\n' for m in messages),
            capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 1, run.stderr)
        responses = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([r['id'] for r in responses], [1, 2, 3])
        self.assertFalse(responses[1]['ok'])
        self.assertTrue(responses[2]['ok'])
        self.assertEqual([item['name'] for item in responses[2]['result']['structuredContent']['data']['members']], ['华东', '华中', '西南'])

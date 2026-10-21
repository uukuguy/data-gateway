import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AgentAnalysisTests(unittest.TestCase):
    def test_application_calculations_use_only_mcp_evidence_and_keep_gaps(self):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/analyze_agent_session.py'),
                '--evidence-dir', str(ROOT / 'docs/validation/agent-demand-session'), '--output-dir', directory],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            facts = json.loads((Path(directory) / 'facts.json').read_text())
            self.assertTrue(all(c['passed'] for c in facts['checks']))
            self.assertAlmostEqual(facts['metrics']['energy_yoy_percent'], 10)
            self.assertAlmostEqual(facts['metrics']['peak_yoy_percent'], 10)
            self.assertFalse(facts['all_history_record_supported'])
            self.assertFalse(facts['real_national_analysis_validated'])
            self.assertGreater(facts['metrics']['province_peak_sum'], facts['metrics']['current_peak'])
            self.assertTrue((Path(directory) / 'report.md').exists())

    def test_application_refuses_different_units_and_scope_for_comparison(self):
        import copy
        sys.path.insert(0, str(ROOT / 'scripts'))
        from analyze_agent_session import comparable
        left = {'query': {'start_time': '2026-06-01T00:00:00+08:00', 'end_time': '2026-09-01T00:00:00+08:00'},
                'result': {'provenance': {'data_ref': 'load', 'object_name': '范围甲', 'indicator': '负荷', 'unit': 'MW', 'origin': 'synthetic'}}}
        for key, value in [('unit', 'GW'), ('object_name', '范围乙')]:
            right = copy.deepcopy(left)
            right['result']['provenance'][key] = value
            with self.assertRaises(ValueError):
                comparable(left, right)

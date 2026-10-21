import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MonthlyValidationTests(unittest.TestCase):
    def test_real_mcp_validation_exports_all_checks_and_restart_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run([sys.executable, str(ROOT / 'scripts/validate_monthly_cache.py'),
                                        '--output-dir', directory, '--step-minutes', '60'],
                                       capture_output=True, text=True, timeout=40)
            self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
            facts = json.loads((Path(directory) / 'facts.json').read_text())
            self.assertEqual(facts['status'], 'passed')
            self.assertEqual(len(facts['checks']), 62)
            self.assertTrue(all(c['passed'] for c in facts['checks']))
            self.assertEqual(facts['origin'], 'synthetic')
            self.assertFalse(facts['real_source_validated'])
            calls = {c['id']: c for c in json.loads((Path(directory) / 'evidence.json').read_text())['calls']}
            self.assertEqual(calls['overlap']['result']['calculation']['cache']['status'], 'partial_hit')
            self.assertTrue(calls['threshold']['result']['calculation']['cache']['hit'])
            self.assertTrue(calls['restart']['result']['calculation']['cache']['hit'])
            self.assertFalse(calls['post_refresh']['result']['calculation']['cache']['hit'])
            self.assertTrue((Path(directory) / 'report.md').exists())

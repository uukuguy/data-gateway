import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AgentReplayTests(unittest.TestCase):
    def test_recorded_agent_session_replays_with_real_client_and_isolated_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/replay_agent_session.py'), '--output-dir', directory],
                                 capture_output=True, text=True, timeout=40)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            root = Path(directory)
            facts = json.loads((root / 'facts.json').read_text())
            self.assertEqual(facts['status'], 'passed')
            self.assertEqual(facts['metrics']['strict_record_raise_count'], 6)
            self.assertTrue((root / 'synthetic-trace.jsonl').exists())
            self.assertFalse(facts['real_national_analysis_validated'])
            rendered = subprocess.run([sys.executable, str(ROOT / 'scripts/render_agent_report.py'),
                '--evidence-dir', directory, '--output', str(root / 'answer.html')], capture_output=True, text=True, timeout=20)
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            self.assertIn('11,440', (root / 'answer.html').read_text())


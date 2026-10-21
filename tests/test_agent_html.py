import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AgentHTMLTests(unittest.TestCase):
    def test_single_file_report_contains_real_mcp_values_and_explicit_synthetic_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.html'
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/render_agent_report.py'), '--output', str(path)],
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            html = path.read_text()
            self.assertIn('11,440', html)
            self.assertIn('183.11', html)
            self.assertIn('合成', html)
            self.assertIn('真实全国', html)
            self.assertGreaterEqual(html.count('<svg'), 3)
            self.assertNotIn('<script src=', html)
            self.assertNotIn('<link rel="stylesheet"', html)
            self.assertIn('source_request_ids', html)

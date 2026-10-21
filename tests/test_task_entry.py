import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TaskEntryTests(unittest.TestCase):
    def test_cli_saves_effective_preset_without_running_a_model(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'preset.json'
            run = subprocess.run([sys.executable, '-m', 'data_gateway.client', 'requirements',
                '--preset', str(ROOT / 'config/task-presets/offline-report.json'),
                '--set', 'delivery.format="markdown"', '--set', 'presentation.charts=false', '--save', str(output)],
                capture_output=True, text=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            preset = json.loads(output.read_text())
            self.assertEqual(preset['delivery']['format'], 'markdown')
            self.assertFalse(preset['presentation']['charts'])
            self.assertTrue(preset['data']['allow_synthetic'])

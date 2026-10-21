import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AgentFixtureTests(unittest.TestCase):
    def test_fixture_is_repeatable_and_covers_scope_units_gaps_and_source_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/build_agent_fixture.py'), '--output-dir', directory],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            root = Path(directory)
            config = json.loads((root / 'gateway.json').read_text())
            data = {d['id']: d for d in config['datasets']}
            self.assertTrue(all(d['origin'] == 'synthetic' for d in data.values()))
            self.assertEqual(data['sim.national.load']['unit'], 'MW')
            self.assertEqual(data['sim.other.load']['unit'], 'GW')
            self.assertFalse(data['sim.unknown.load']['semantics_confirmed'])
            national = json.loads((root / data['sim.national.load']['path']).read_text())
            current = [p for p in national if p['time'].startswith('2026')]
            self.assertEqual(len(current), 92 * 96)
            self.assertTrue((root / 'manifest.json').exists())
            self.assertFalse((root / data['sim.broken.load']['path']).exists())
            a = json.loads((root / data['sim.province_a.load']['path']).read_text())
            b = json.loads((root / data['sim.province_b.load']['path']).read_text())
            self.assertEqual([p['value'] for p in current], [x['value'] + y['value'] for x, y in zip(a, b)])
            self.assertGreater(max(p['value'] for p in a) + max(p['value'] for p in b), max(p['value'] for p in current))

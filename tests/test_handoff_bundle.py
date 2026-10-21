import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HandoffBundleTests(unittest.TestCase):
    def test_bundle_contains_client_and_pinned_dependencies_without_claiming_target_wheels(self):
        with tempfile.TemporaryDirectory() as directory:
            run = subprocess.run([sys.executable, str(ROOT / 'scripts/prepare_handoff.py'), '--output-dir', directory],
                                 capture_output=True, text=True, timeout=40)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            root = Path(directory) / 'bundle'
            manifest = json.loads((root / 'MANIFEST.json').read_text())
            self.assertFalse(manifest['fully_offline_install_ready'])
            self.assertFalse(manifest['third_party_wheels_included'])
            self.assertTrue((root / 'requirements.txt').exists())
            self.assertTrue((root / 'src/data_gateway/client.py').exists())
            for name, digest in manifest['sha256'].items():
                self.assertEqual(hashlib.sha256((root / name).read_bytes()).hexdigest(), digest)
            self.assertFalse(any('.cache' in p.parts or '__pycache__' in p.parts for p in root.rglob('*')))

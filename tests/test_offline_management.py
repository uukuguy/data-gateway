import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import serve_offline

class OfflineManagementTests(unittest.TestCase):
    def test_management_credential_is_private_persistent_and_distinct(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            token = serve_offline.management_credential(root, 'mcp-token')
            self.assertNotEqual(token, 'mcp-token')
            self.assertEqual(token, serve_offline.management_credential(root, 'mcp-token'))
            self.assertEqual((root / 'management-token').stat().st_mode & 0o777, 0o600)

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
DRIVER_PATHS = (
    ROOT / 'providers/grid-database/src/grid_database/database/drivers.py',
    ROOT / 'services/epri-catalog-mcp/src/epri_catalog/database/drivers.py',
    ROOT / 'services/epri-query-mcp/src/epri_query/database/drivers.py',
)
REQUIRED_MARKERS = (
    'SET TRANSACTION READ ONLY',
    '_ALLOWED_CONFIG_KEYS',
    "ZoneInfo('Asia/Shanghai')",
    '_load_credentials',
)


class DriverParityTests(unittest.TestCase):
    def test_all_database_driver_copies_share_security_and_time_invariants(self):
        for path in DRIVER_PATHS:
            text = path.read_text(encoding='utf-8')
            for marker in REQUIRED_MARKERS:
                with self.subTest(path=str(path.relative_to(ROOT)), marker=marker):
                    self.assertIn(marker, text)

import unittest
from grid_database.database.backend import DatabaseBackend

NOTES = ['2026年夏季窗口', 'SYN_扩展表', '分钟值由15分钟信号零阶保持']

class FakeDriver:
    name = 'sqlite'
    def cache_identity(self):
        return 'fake-identity'

class ProvenanceTests(unittest.TestCase):
    def test_synthetic_provenance_carries_origin_binding_and_notes(self):
        backend = DatabaseBackend(FakeDriver(), source_id='synthetic-grid-library-v1', origin='synthetic')
        provenance = backend.provenance()
        self.assertEqual(provenance['origin'], 'synthetic')
        self.assertEqual(provenance['binding'], 'synthetic')
        self.assertEqual(provenance['source_nature'], 'synthetic_research')
        self.assertEqual(provenance['source_instance'], 'synthetic-grid-library-v1')
        self.assertEqual(provenance['database_driver'], 'sqlite')
        self.assertEqual(provenance['source_notes'], NOTES)

import json
import tempfile
import unittest
from pathlib import Path

from grid_database.binding import BindingError, BindingStore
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


class BindingStoreTests(unittest.TestCase):
    def test_switch_persists_generation_and_failed_switch_keeps_the_previous_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'state'
            state.mkdir()
            (state / '.gateway.applied.json').write_text('{}')
            report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
            report_dir.mkdir(parents=True)
            suite = root / 'suite'
            suite.mkdir()
            (suite / 'metadata.sqlite').write_bytes(b'')
            (suite / 'data.sqlite').write_bytes(b'')
            (report_dir / 'report.json').write_text(json.dumps({
                'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
                'logical_hashes': {'metadata.sqlite': 'abc', 'data.sqlite': 'def'},
            }))
            store = BindingStore(state, root, hashes=lambda path: 'abc' if path.name.startswith('metadata') else 'def')
            store.prepare(defaults={'name': 'sqlite'})
            self.assertEqual(store.active()['name'], 'sqlite')
            switched = store.switch('synthetic')
            self.assertEqual(switched['name'], 'synthetic')
            self.assertEqual(switched['generation'], 2)
            self.assertEqual(switched['origin'], 'synthetic')
            reloaded = BindingStore(state, root, hashes=store.hashes)
            self.assertEqual(reloaded.active()['name'], 'synthetic')
            with self.assertRaises(BindingError) as raised:
                store.switch('dameng')
            self.assertEqual(raised.exception.reason, 'binding_unavailable')
            self.assertEqual(json.loads((state / 'providers/grid-default/active-binding.json').read_text())['name'], 'synthetic')

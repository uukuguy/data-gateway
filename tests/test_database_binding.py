import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gateway.default_installation import sources
from data_gateway.instance_context import InstanceContext
from data_gateway.tool_profiles import publication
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


def host_for(root, database):
    path = root / 'gateway.json'
    path.write_text(json.dumps({
        'data_backend': 'database', 'database': database,
        'measurement': {'mode': 'disabled'},
        'toolset_sources': [p for p in sources() if not Path(p).stem.startswith('epri_')],
        'limits': {'cache_path': None},
    }))
    return InstanceContext.from_file(path)


def hash_stub(path):
    return 'abc' if path.name.startswith('metadata') else 'def'


class CaptureTests(unittest.TestCase):
    def test_open_primary_keeps_the_backend_captured_before_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / 'first.sqlite'
            suite = root / 'suite'
            suite.mkdir()
            data = suite / 'data.sqlite'
            metadata = suite / 'metadata.sqlite'
            with sqlite3.connect(first) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
                db.execute('INSERT INTO ITEMS VALUES(?)', ('ONE',))
            with sqlite3.connect(data) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
                db.execute('INSERT INTO ITEMS VALUES(?)', ('TWO',))
            with sqlite3.connect(metadata) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
            state = root / 'state'
            state.mkdir()
            (state / '.gateway.applied.json').write_text('{}')
            report_dir = root / 'docs/validation/synthetic-research-suite-20261111'
            report_dir.mkdir(parents=True)
            (report_dir / 'report.json').write_text(json.dumps({
                'status': 'passed', 'directory': str(suite), 'origin': 'synthetic',
                'logical_hashes': {'metadata.sqlite': 'abc', 'data.sqlite': 'def'},
            }))
            config_dir = root / 'config'
            config_dir.mkdir()
            (config_dir / 'gateway.database.sqlite.json').write_text(json.dumps({
                'database': {
                    'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                    'schemas': ['main'], 'data_path': str(first), 'metadata_path': str(first),
                },
            }))
            host = host_for(root, {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(first), 'metadata_path': str(first),
            })
            host.data_sources.attach_binding_store(state, root, hashes=hash_stub)
            host.data_sources.binding_store.prepare(defaults={'name': 'sqlite'})
            captured = host.data_sources.open_primary()
            self.assertEqual(captured.provenance()['binding'], 'sqlite')
            host.data_sources.binding_store.switch('synthetic')
            current = host.data_sources.open_primary()
            self.assertEqual(captured.provenance()['binding'], 'sqlite')
            self.assertEqual(current.provenance()['binding'], 'synthetic')
            self.assertNotEqual(captured.driver.cache_identity(), current.driver.cache_identity())

    def test_dameng_publication_disables_readonly_sql(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sqlite_file = root / 'data.sqlite'
            with sqlite3.connect(sqlite_file) as db:
                db.execute('CREATE TABLE ITEMS(ID TEXT)')
            dameng = host_for(root, {
                'driver': 'dameng', 'origin': 'source', 'source_id': 'internal-service-copy',
                'schemas': ['SG_DATACENTER'], 'credentials_file': 'missing-credentials.json',
            })
            with patch('grid_database.database.drivers.DamengDriver.session', side_effect=AssertionError('live connection')):
                published = publication(dameng)['published_tools']
            self.assertNotIn('prepare_readonly_sql', published)
            sqlite_host = host_for(root, {
                'driver': 'sqlite', 'origin': 'source', 'source_id': 'local-business-copy',
                'schemas': ['main'], 'data_path': str(sqlite_file), 'metadata_path': str(sqlite_file),
            })
            self.assertIn('prepare_readonly_sql', publication(sqlite_host)['published_tools'])

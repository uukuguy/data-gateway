import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from data_gateway.atomic_files import atomic_write_json
from data_gateway.connection_secrets import lookup, save
from grid_database.binding import BindingStore


class AtomicFileTests(unittest.TestCase):
    def test_atomic_write_json_sets_restricted_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'nested' / 'secret.json'
            atomic_write_json(target, {'token': 'abc'}, mode=0o600)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_concurrent_connection_secrets_save_preserves_all_keys(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {'DATA_GATEWAY_STATE_DIR': directory}
        ):
            barrier = threading.Barrier(8)
            errors = []

            def worker(idx):
                try:
                    barrier.wait()
                    save(f'MCP_AUTH_KEY_{idx}', f'Bearer token-{idx}')
                except BaseException as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            for i in range(8):
                self.assertEqual(lookup(f'MCP_AUTH_KEY_{i}'), f'Bearer token-{i}')

    def test_concurrent_binding_switch_increments_generation_monotonically(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state'
            data = root / 'data.sqlite'
            metadata = root / 'metadata.sqlite'
            for db in (data, metadata):
                with sqlite3.connect(db) as conn:
                    conn.execute('CREATE TABLE MARKER(ID TEXT)')
            cfg = root / 'config'
            cfg.mkdir()
            (cfg / 'gateway.database.sqlite.json').write_text(
                f'{{"database": {{"driver": "sqlite", "origin": "source", "source_id": "s", "schemas": ["main"], "data_path": "{data}", "metadata_path": "{metadata}"}}}}'
            )
            store = BindingStore(state, root)
            store.prepare(defaults={'name': 'sqlite'})
            barrier = threading.Barrier(8)
            generations = []
            lock = threading.Lock()
            errors = []

            def worker():
                try:
                    barrier.wait()
                    view = BindingStore(state, root).switch('sqlite')
                    with lock:
                        generations.append(view['generation'])
                except BaseException as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            self.assertEqual(sorted(generations), list(range(2, 10)))
            self.assertEqual(store.active()['generation'], 9)

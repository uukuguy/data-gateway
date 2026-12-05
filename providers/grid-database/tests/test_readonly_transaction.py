import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from grid_database.database.drivers import DamengDriver


class ReadonlyTests(unittest.TestCase):
    def test_native_transaction_is_readonly_before_exposure(self):
        statements = []
        connect_kwargs = {}

        class Cursor:
            def execute(self, sql):
                statements.append(sql)

            def close(self):
                pass

        def fake_connect(**kwargs):
            connect_kwargs.update(kwargs)
            return SimpleNamespace(cursor=lambda: Cursor(), rollback=lambda: None, close=lambda: None)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'credentials.json'
            path.write_text(json.dumps({
                'server': 'test',
                'port': 5236,
                'user': 'test',
                'password': 'secret',
                'autoCommit': True,
                'unexpected_option': 'ignored',
            }))
            with patch('sys.platform', 'linux'), patch.dict('sys.modules', {'dmPython': SimpleNamespace(connect=fake_connect)}):
                with DamengDriver(path).session():
                    self.assertEqual(statements, ['SET TRANSACTION READ ONLY'])
                    self.assertFalse(connect_kwargs['autoCommit'])
                    self.assertNotIn('unexpected_option', connect_kwargs)

    def test_readonly_setup_failure_closes_connection_and_does_not_yield(self):
        events = []

        class Cursor:
            def execute(self, sql):
                raise RuntimeError('unsupported transaction mode')

            def close(self):
                events.append('cursor_closed')

        con = SimpleNamespace(
            cursor=lambda: Cursor(),
            rollback=lambda: events.append('rollback'),
            close=lambda: events.append('close'),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'credentials.json'
            path.write_text(json.dumps({'server': 'test', 'port': 5236, 'user': 'test', 'password': 'test'}))
            with patch('sys.platform', 'linux'), patch.dict('sys.modules', {'dmPython': SimpleNamespace(connect=lambda **kwargs: con)}):
                with self.assertRaises(RuntimeError):
                    with DamengDriver(path).session():
                        self.fail('Must not expose a writable session')
        self.assertEqual(events, ['cursor_closed', 'rollback', 'close'])

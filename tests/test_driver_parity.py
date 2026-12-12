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

class DriverBehaviorParityTests(unittest.TestCase):
    def test_native_readonly_setup_and_cleanup_across_packages(self):
        import importlib
        import json
        import sys
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch

        paths = [ROOT / 'services/epri-catalog-mcp/src', ROOT / 'services/epri-query-mcp/src']
        with patch.object(sys, 'path', [*(str(p) for p in paths), *sys.path]):
            modules = [importlib.import_module(name) for name in (
                'grid_database.database.drivers', 'epri_catalog.database.drivers',
                'epri_query.database.drivers')]
        with tempfile.TemporaryDirectory() as tmp:
            credentials = Path(tmp) / 'credentials.json'
            credentials.write_text(json.dumps({'server': 'fixture', 'port': 5236, 'user': 'u', 'password': 'p', 'autoCommit': True}))
            for module in modules:
                events = []
                class Cursor:
                    description = [('N',)]
                    def execute(self, sql, *args): events.append(sql)
                    def fetchmany(self, limit): return [(1,)]
                    def close(self): events.append('cursor_closed')
                connection = SimpleNamespace(cursor=lambda: Cursor(), rollback=lambda: events.append('rollback'),
                                             close=lambda: events.append('close'))
                def connect(**kwargs):
                    self.assertFalse(kwargs['autoCommit'])
                    return connection
                with self.subTest(module=module.__name__), patch.object(module.sys, 'platform', 'linux'), \
                     patch.dict(sys.modules, {'dmPython': SimpleNamespace(connect=connect)}):
                    self.assertEqual(module._time_key("2026-01-01 08:00:00.012345678"),
                                     module._time_key("2026-01-01T00:00:00.012345678Z"))
                    with module.DamengDriver(credentials).session() as session:
                        self.assertEqual(events[0], 'SET TRANSACTION READ ONLY')
                        self.assertEqual(session.read('SELECT 1'), [{'N': 1}])
                        with self.assertRaises(ValueError): session.read('DELETE FROM fixture')
                    self.assertEqual(events[-2:], ['rollback', 'close'])
                    class FailedCursor(Cursor):
                        def execute(self, sql, *args):
                            if sql.startswith('SELECT'):
                                raise RuntimeError('CODE: -608 fixture')
                            super().execute(sql, *args)
                    failed = SimpleNamespace(cursor=lambda: FailedCursor(), rollback=lambda: events.append('failed_rollback'),
                                             close=lambda: events.append('failed_close'))
                    with patch.dict(sys.modules, {'dmPython': SimpleNamespace(connect=lambda **kwargs: failed)}):
                        with self.assertRaises(module.SourceError) as caught:
                            with module.DamengDriver(credentials).session() as session:
                                session.read('SELECT 1')
                    self.assertEqual(caught.exception.reason, 'query_timeout')
                    self.assertEqual(events[-2:], ['failed_rollback', 'failed_close'])

class IsolatedDriverTests(unittest.TestCase):
    def test_session_reuses_transaction_and_stops_blocked_read(self):
        import importlib
        import json
        import os
        import sys
        import tempfile
        import time
        from unittest.mock import patch

        package_paths = [ROOT / 'services/epri-catalog-mcp/src', ROOT / 'services/epri-query-mcp/src']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'dmPython.py').write_text('''
import time
class Cursor:
    description = [('N',)]
    def execute(self, sql, *args):
        if 'BLOCK' in sql: time.sleep(10)
    def fetchmany(self, limit): return [(1,)]
    def close(self): pass
class Connection:
    def cursor(self): return Cursor()
    def rollback(self):
        import os
        with open(os.environ['DG_ISOLATION_TEST_LOG'], 'a') as output: output.write('rollback\\n')
    def close(self):
        import os
        with open(os.environ['DG_ISOLATION_TEST_LOG'], 'a') as output: output.write('close\\n')
def connect(**kwargs): return Connection()
''')
            creds = root / 'credentials.json'
            creds.write_text(json.dumps({'server': 'fixture', 'port': 5236, 'user': 'u', 'password': 'p'}))
            with patch.object(sys, 'path', [tmp, *(str(p) for p in package_paths), *sys.path]):
                modules = [importlib.import_module(name) for name in ('grid_database.database.drivers',
                           'epri_catalog.database.drivers', 'epri_query.database.drivers')]
                for module in modules:
                    with self.subTest(module=module.__name__), patch.object(module.sys, 'platform', 'linux'), \
                         patch.dict(os.environ, {'DATA_GATEWAY_DAMENG_ISOLATION': '1', 'DG_ISOLATION_TEST_LOG': str(root / 'events')}):
                        driver = module.DamengDriver(creds, timeout=1.5)
                        with driver.session() as clean_session:
                            self.assertEqual(clean_session.read('SELECT 1'), [{'N': 1}])
                        self.assertIn('rollback', (root / 'events').read_text())
                        self.assertIn('close', (root / 'events').read_text())
                        start = time.monotonic()
                        with self.assertRaises(module.SourceError) as error:
                            with driver.session() as session:
                                self.assertEqual(session.read('SELECT 1'), [{'N': 1}])
                                self.assertEqual(session.read('SELECT 2'), [{'N': 1}])
                                session.read('SELECT BLOCK')
                        self.assertEqual(error.exception.reason, 'query_timeout')
                        self.assertLess(time.monotonic() - start, 5)

    def test_capacity_exhaustion_fails_before_starting_worker(self):
        import importlib
        import sys
        from unittest.mock import patch
        paths = [ROOT / 'services/epri-catalog-mcp/src', ROOT / 'services/epri-query-mcp/src']
        with patch.object(sys, 'path', [*(str(p) for p in paths), *sys.path]):
            modules = [importlib.import_module(name) for name in (
                'grid_database.database.isolated_dameng', 'epri_catalog.database.isolated_dameng',
                'epri_query.database.isolated_dameng')]
        for module in modules:
            with self.subTest(module=module.__name__):
                for _ in range(16):
                    self.assertTrue(module._CAPACITY.acquire(blocking=False))
                try:
                    with self.assertRaises(module.SourceError) as caught:
                        with module.isolated_session({}, 0.01):
                            self.fail('No worker may start without capacity')
                    self.assertEqual(caught.exception.reason, 'query_timeout')
                finally:
                    for _ in range(16):
                        module._CAPACITY.release()

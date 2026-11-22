"""Regression tests for defects found in the v1.1.0 design and code review."""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import anyio

from data_gateway.cache import ResultCache
from data_gateway.contracts import ArgumentRejection, DatabaseSeriesMapping
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver, _compare_time
from data_gateway.default_toolsets.shared import DefaultToolContext
from data_gateway.measurement import SourceError
from data_gateway.network_models import NetworkModels


class NaiveTimestampTests(unittest.TestCase):
    def test_naive_source_text_matches_beijing_offset(self):
        self.assertEqual(_compare_time('2026-07-15 00:00:00', '2026-07-15T00:00:00+08:00'), 0)
        self.assertLess(_compare_time('2026-07-15 20:00:00', '2026-07-16T00:00:00+08:00'), 0)
        self.assertLess(_compare_time('2026-07-14 20:00:00', '2026-07-15T00:00:00+08:00'), 0)


class SeriesRejectionTests(unittest.TestCase):
    def test_unknown_mapping_column_is_not_a_source_read_error(self):
        from grid_database.database.access import _read_series
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        path = root / 'data.sqlite'
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE H_2025(ID TEXT, MEAS_TYPE TEXT, DATASOURCE_ID TEXT, CREATE_TIME TIMESTAMP, V00 TEXT)")
        backend = DatabaseBackend(SQLiteDriver(path), schemas=['main'])
        mapping = DatabaseSeriesMapping(id='power', table_pattern='main.H_{year}', value_columns=['V00'],
                                         sample_seconds=60, bucket_seconds=60, measurement_column='NOT_A_COLUMN')
        gateway = SimpleNamespace(database=backend, limits=SimpleNamespace(
            max_scan_points=6_000_000, max_query_seconds=30, chunk_days=7, max_output_points=1000))
        with self.assertRaises(ArgumentRejection) as caught:
            _read_series(gateway, mapping, '001', 'P', 'A', 'ref',
                         '2025-01-01T00:00:00+08:00', '2025-01-01T00:03:00+08:00', {'unit': None}, False)
        self.assertEqual(caught.exception.scope['value'], 'NOT_A_COLUMN')


class BindingStatusTests(unittest.TestCase):
    def test_missing_binding_during_time_resolution_is_unavailable(self):
        tool = DefaultToolContext.__new__(DefaultToolContext)
        tool.gateway = SimpleNamespace(limits=SimpleNamespace(max_query_seconds=5))
        tool.tool_profile = {'tool_availability': {'query_database_series': {'status': 'configured'}},
                              'published_tools': ['query_database_series'],
                              'configured_tools': ['query_database_series']}
        tool.declared_tools = {}
        tool.limiter = anyio.CapacityLimiter(1)
        tool._availability_generation = None

        async def wrap(name, arguments, response):
            return response

        tool.wrap_response = wrap

        def missing(*args, **kwargs):
            raise SourceError('binding_unavailable', 'sqlite 绑定不可用')

        async def run():
            with patch('data_gateway.time_defaults.resolve_time_arguments', side_effect=missing):
                return await tool.execute('query_database_series', end_time=None)

        response = anyio.run(run)
        self.assertEqual(response['status'], 'unavailable')
        self.assertEqual(response['gaps'][0]['reason'], 'binding_unavailable')


class CacheFallbackTests(unittest.TestCase):
    def test_one_locked_read_does_not_keep_the_stale_sqlite_row(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        path = root / 'statistics.sqlite3'
        cache = ResultCache(path)
        self.assertTrue(cache._store('month', {'n': 1}, 3600, 10, 1_000_000))
        original = cache._database
        state = {'failed': False}

        from contextlib import contextmanager

        @contextmanager
        def flaky():
            if not state['failed']:
                state['failed'] = True
                raise sqlite3.OperationalError('database is locked')
            with original() as db:
                yield db

        cache._database = flaky
        self.assertIsNone(cache._read('month', 10, 1_000_000))
        self.assertIsNotNone(cache.path)
        self.assertTrue(cache._store('month', {'n': 2}, 3600, 10, 1_000_000))
        reloaded = ResultCache(path)
        value, _age, _ttl = reloaded._read('month', 10, 1_000_000)
        self.assertEqual(value['n'], 2)


class ClockTests(unittest.TestCase):
    def test_backward_step_does_not_make_a_cached_month_younger(self):
        from data_gateway.monthly_cache import MonthlySamples
        cache = ResultCache()
        cache.effective_now()
        start = datetime(2026, 7, 1, tzinfo=ZoneInfo('Asia/Shanghai'))
        end = datetime(2026, 7, 2, tzinfo=ZoneInfo('Asia/Shanghai'))
        acquired = cache.effective_now()
        payload = {'segments': [{'start': start.isoformat(), 'end': end.isoformat(),
                                  'points': [{'valid': True, 'time': start.isoformat(), 'value': 1}],
                                  'acquired': acquired}]}
        cache._read = lambda *args, **kwargs: (payload, 0, 30)
        limits = SimpleNamespace(cache_entries=10, cache_ttl_seconds=30, cache_max_bytes=1_000_000)
        samples = MonthlySamples(cache, limits, {'series': 'power'}, start, end, 'use', 'req', lambda *args: iter([[]]), 120)
        mark = cache._clock_mark
        with patch('data_gateway.cache.time.time', return_value=mark[0] - 3600), \
             patch('data_gateway.cache.time.monotonic', return_value=mark[1] + 40), \
             patch('data_gateway.monthly_cache.time.time', return_value=mark[0] - 3600):
            list(samples.batches())
        self.assertEqual(samples.reused, 0)
        self.assertEqual(samples.fetched, 1)


class ModelLivenessTests(unittest.TestCase):
    def test_reused_pid_does_not_keep_a_dead_build_queued(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        db = root / 'source.sqlite'
        with sqlite3.connect(db) as connection:
            connection.execute('CREATE TABLE ITEMS(ID TEXT)')
        backend = DatabaseBackend(SQLiteDriver(db), source_id='fixture', schemas=['main'])
        rules = Path('config/business/model-selection.json').resolve()
        cache = root / 'models'
        cache.mkdir()
        ref = 'ab' * 32
        (cache / (ref + '.job.json')).write_text(json.dumps({
            'job_ref': ref, 'state': 'running', 'owner_pid': os.getpid(), 'owner_token': 'not-this-process-start',
            'created_at': time.time(),
        }))
        service = NetworkModels(backend, cache, rules, schema='main')
        self.addCleanup(service.close)
        job = service.job(ref)
        self.assertEqual(job['state'], 'failed')
        self.assertEqual(job['error']['reason'], 'model_build_interrupted')

    def test_job_stays_readable_from_the_binding_that_created_it(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        db = root / 'source.sqlite'
        with sqlite3.connect(db) as connection:
            connection.execute('CREATE TABLE ITEMS(ID TEXT)')
        backend = DatabaseBackend(SQLiteDriver(db), source_id='fixture', schemas=['main'])
        rules = Path('config/business/model-selection.json').resolve()
        sqlite_root = root / 'model-cache' / 'sqlite'
        sqlite_root.mkdir(parents=True)
        ref = 'cd' * 32
        (sqlite_root / (ref + '.job.json')).write_text(json.dumps({
            'job_ref': ref, 'state': 'running', 'owner_pid': os.getpid(), 'stage': 'extract',
            'created_at': time.time(),
        }))
        synthetic = NetworkModels(backend, root / 'model-cache' / 'synthetic', rules, schema='main')
        self.addCleanup(synthetic.close)
        self.assertEqual(synthetic.job(ref)['state'], 'running')

    def test_close_does_not_wait_for_the_running_build(self):
        import threading
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        db = root / 'source.sqlite'
        with sqlite3.connect(db) as connection:
            connection.execute('CREATE TABLE ITEMS(ID TEXT)')
        backend = DatabaseBackend(SQLiteDriver(db), source_id='fixture', schemas=['main'])
        rules = Path('config/business/model-selection.json').resolve()
        service = NetworkModels(backend, root / 'models', rules, schema='main')
        entered, release = threading.Event(), threading.Event()
        original = service._extract

        def slow(arguments, progress=None):
            entered.set()
            release.wait(5)
            return original(arguments, progress)

        service._extract = slow
        try:
            service.build('north')
            self.assertTrue(entered.wait(2))
            started = time.monotonic()
            service.close()
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            release.set()
            service.executor.shutdown(wait=True)


class CatalogNumberTests(unittest.TestCase):
    def test_numeric_condition_rejects_identifiers_that_do_not_round_trip(self):
        text = Path('src/data_gateway/assets/database-catalog.html').read_text()
        self.assertIn('Number.isSafeInteger', text)
        self.assertIn('请改用文本', text)

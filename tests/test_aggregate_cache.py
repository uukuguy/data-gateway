import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.database.exploration import Exploration


class AggregateCacheGuidanceTests(unittest.TestCase):
    def test_discovery_describes_monthly_buckets(self):
        from data_gateway.exploration_guidance import guidance
        class Backend:
            class driver:
                name = 'sqlite'
            def _catalog(self):
                return []
        backend = Backend()
        described = guidance(backend, aggregate_cache=True)['query_contract']['table_aggregate_cache']
        self.assertTrue(described['configured'])
        self.assertEqual(described['tools'], ['prepare_data_query', 'execute_data_query'])
        self.assertEqual(described['result_field'], 'data.aggregate_cache')
        self.assertIn('不要写时区偏移', described['time_range']['bound_shape'])
        self.assertEqual(described['time_range']['bucket'], '该列的自然月')
        self.assertIn('table_aggregate_cache', guidance(backend)['routes'][1]['selection_rules'][5])
        self.assertFalse(guidance(backend, aggregate_cache=False)['query_contract']['table_aggregate_cache']['configured'])


class AggregateCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'data.sqlite'
        self.cache = Path(self.directory.name) / 'table-aggregates.sqlite3'
        schema = {'columns': [{'name': 'ID', 'type_name': 'VARCHAR'},
                              {'name': 'CREATE_TIME', 'type_name': 'TIMESTAMP'},
                              {'name': 'VALUE', 'type_name': 'NUMERIC'}],
                  'primary_and_unique_keys': []}
        with sqlite3.connect(self.path) as connection:
            connection.execute('CREATE TABLE _dg_info (key TEXT PRIMARY KEY, value TEXT)')
            connection.execute("INSERT INTO _dg_info VALUES ('state','complete')")
            connection.execute('CREATE TABLE _dg_tables (source_schema TEXT, source_table TEXT, physical_name TEXT, storage TEXT, category TEXT, row_count INTEGER, schema_json TEXT, imported INTEGER)')
            connection.execute('INSERT INTO _dg_tables VALUES (?,?,?,?,?,?,?,1)',
                               ('main', 'MEA', 't_mea', 'metadata', 'recent_history', 3, json.dumps(schema)))
            connection.execute('CREATE TABLE t_mea (ID TEXT, CREATE_TIME TEXT, VALUE TEXT)')
            connection.executemany('INSERT INTO t_mea VALUES (?,?,?)', [
                ('0101110000', '2024-01-01 00:00:00.000000', '10'),
                ('0101120000', '2024-06-01 00:00:00.000000', '2'),
                ('0101130000', '2024-12-31 23:00:00.000000', '2')])
            connection.execute('CREATE INDEX idx_id ON t_mea(ID)')
            connection.execute('CREATE INDEX idx_time ON t_mea(CREATE_TIME)')
            connection.execute('CREATE INDEX idx_value ON t_mea(VALUE)')
        self.backend = DatabaseBackend(SQLiteDriver(self.path), source_id='test-copy', schemas=['main'])
        self.exploration = Exploration(self.backend, self.cache)

    def test_whole_table_count_and_time_bounds_do_not_scan(self):
        request = {'table': 'MEA', 'columns': [], 'aggregates': [
            {'op': 'count', 'field': 't.ID', 'as': 'n'},
            {'op': 'min', 'field': 't.CREATE_TIME', 'as': 'mn'},
            {'op': 'max', 'field': 't.CREATE_TIME', 'as': 'mx'}], 'limit': 5}
        plan = self.exploration.prepare(request)
        self.assertFalse(plan['query_executed'])
        self.assertTrue(plan['aggregate_cache']['available'])
        statements = []
        original = self.backend.driver.session
        from contextlib import contextmanager
        @contextmanager
        def trace(timeout=None):
            with original(timeout=timeout) as session:
                read = session.read
                def record(sql, parameters=(), max_rows=1000):
                    statements.append(sql)
                    return read(sql, parameters, max_rows)
                session.read = record
                yield session
        self.backend.driver.session = trace
        result = self.exploration.query(request, plan['query_ref'])
        self.assertEqual(result['rows'], [{'n': 3, 'mn': '2024-01-01 00:00:00.000000', 'mx': '2024-12-31 23:00:00.000000'}])
        self.assertTrue(result['aggregate_cache']['served_from_cache'])
        self.assertFalse(result['aggregate_cache']['data_scan'])
        self.assertFalse(result['truncated'])
        self.assertFalse(any('COUNT(' in sql for sql in statements))
        self.assertFalse(any('ORDER BY' in sql for sql in statements))

    def test_explicit_bypass_scans_instead_of_using_cache(self):
        request = {'table': 'MEA', 'columns': [], 'aggregates': [
            {'op': 'count', 'field': '*', 'as': 'n'}], 'limit': 5}
        self.assertTrue(self.exploration.query(request)['aggregate_cache']['served_from_cache'])
        request['cache_policy'] = 'bypass'
        plan = self.exploration.prepare(request)
        self.assertNotIn('aggregate_cache', plan)
        response = self.exploration.query(request, plan['query_ref'])
        self.assertEqual(response['rows'], [{'n': 3}])
        self.assertNotIn('aggregate_cache', response)
        request['cache_policy'] = 'use'
        request['purpose'] = 'exact_reconciliation'
        result = self.exploration.query(request)
        self.assertNotIn('aggregate_cache', result)
        self.assertTrue(result['aggregate_cache_bypassed'])
        self.assertFalse(result['transaction_snapshot_verified'])
        self.assertEqual(result['exact_reconciliation']['status'], 'unverified')

    def test_filtered_count_and_numeric_min_still_execute(self):
        counted = self.exploration.query({'table': 'MEA', 'columns': [], 'filters': [{'field': 't.ID', 'op': 'eq', 'value': '0101120000'}],
                                          'aggregates': [{'op': 'count', 'field': 't.ID', 'as': 'n'}], 'limit': 5})
        self.assertEqual(counted['rows'], [{'n': 1}])
        self.assertNotIn('aggregate_cache', counted)
        minimum = self.exploration.query({'table': 'MEA', 'columns': [], 'aggregates': [{'op': 'min', 'field': 't.VALUE', 'as': 'mn'}], 'limit': 5})
        self.assertEqual(minimum['rows'], [{'mn': '2'}])
        self.assertNotIn('aggregate_cache', minimum)

    def test_month_buckets_answer_a_time_range(self):
        request = {'table': 'MEA', 'columns': [], 'filters': [
            {'field': 't.CREATE_TIME', 'op': 'range', 'value': ['2024-01-01 00:00:00.000000', '2024-07-01 00:00:00.000000']}],
                   'aggregates': [{'op': 'count', 'field': 't.ID', 'as': 'n'},
                                  {'op': 'min', 'field': 't.CREATE_TIME', 'as': 'mn'},
                                  {'op': 'max', 'field': 't.CREATE_TIME', 'as': 'mx'}], 'limit': 5}
        first = self.exploration.query(request)
        self.assertEqual(first['rows'], [{'n': 2, 'mn': '2024-01-01 00:00:00.000000', 'mx': '2024-06-01 00:00:00.000000'}])
        self.assertEqual(first['aggregate_cache']['basis'], 'monthly_index_buckets')
        self.assertEqual(first['aggregate_cache']['index_range_reads'], 0)
        january = {'table': 'MEA', 'columns': [], 'filters': [
            {'field': 't.CREATE_TIME', 'op': 'range', 'value': ['2024-01-15 00:00:00.000000', '2024-01-20 00:00:00.000000']}],
                   'aggregates': [{'op': 'count', 'field': 't.ID', 'as': 'n'}], 'limit': 5}
        self.assertEqual(self.exploration.query(january)['rows'], [{'n': 0}])
        statements = []
        original = self.backend.driver.session
        from contextlib import contextmanager
        @contextmanager
        def trace(timeout=None):
            with original(timeout=timeout) as session:
                read = session.read
                def record(sql, parameters=(), max_rows=1000):
                    statements.append(sql)
                    return read(sql, parameters, max_rows)
                session.read = record
                yield session
        self.backend.driver.session = trace
        again = self.exploration.query(request)
        self.assertEqual(again['rows'], first['rows'])
        self.assertFalse(any('COUNT(' in sql for sql in statements))

    def test_startup_rebuilds_a_stale_large_table_once(self):
        from data_gateway.database.aggregate_cache import CACHE_VERSION, TableAggregateCache, _identity, refresh_expired
        cache = TableAggregateCache(self.cache)
        table = self.backend._table('MEA')
        cache.write(_identity(self.backend, table), {'cache_version': 1, 'row_count': 3, 'columns': {}, 'built_at': '2000-01-01T00:00:00+00:00'})
        first = refresh_expired(self.backend, self.cache, min_rows=1)
        self.assertEqual(first['rebuilt'], ['main.MEA'])
        stored = cache.read(_identity(self.backend, table))
        self.assertEqual(stored['cache_version'], CACHE_VERSION)
        self.assertEqual(stored['months']['column'], 'CREATE_TIME')
        self.assertGreaterEqual(len(stored['months']['buckets']), 12)
        second = refresh_expired(self.backend, self.cache, min_rows=1)
        self.assertEqual(second['rebuilt'], [])
        self.assertEqual(second['fresh'], 1)

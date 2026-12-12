import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from data_gateway.database.aggregate_cache import _profile

class DamengAggregateTests(unittest.TestCase):
    def test_exact_counts_months_and_nulls(self):
        statements=[]
        class Session:
            def read(self, sql, parameters, max_rows):
                statements.append(sql)
                if 'AS "marker"' in sql:
                    return [{'marker':'2024-01-03 00:00:00.000000'}]
                if 'GROUP BY' in sql:
                    return [{'month':'2024-01','n':2,'mn':'2024-01-02 00:00:00','mx':'2024-01-03 00:00:00.000000'}]
                if 'COUNT(*)' in sql:
                    return [{'n': 2 if ' WHERE ' in sql else 3, 'nonnull': 2, 'mn': '2024-01-02 00:00:00.000000', 'mx': '2024-01-03 00:00:00.000000'}]
                raise AssertionError(sql)
        class Driver:
            name='dameng'
            def indexes(self, table):
                return [{'name':'I_TIME','columns':['CREATE_TIME']}]
            @contextmanager
            def session(self):
                yield Session()
        backend=SimpleNamespace(driver=Driver())
        table=SimpleNamespace(physical='"S"."T"',row_count=999)
        profile=_profile(backend,table,{'CREATE_TIME':'TIMESTAMP','VALUE':'NUMBER'})
        self.assertEqual(profile['row_count'],3)
        self.assertTrue(profile['columns']['CREATE_TIME']['nulls'])
        self.assertEqual(profile['months']['buckets'][0]['n'],2)
        self.assertNotIn('INDEXED BY',' '.join(statements))
        self.assertIn('expires_at',profile)

class ChangeMarkerTests(unittest.TestCase):
    def test_marker_change_invalidates_before_ttl(self):
        from data_gateway.database.aggregate_cache import _dameng_unchanged
        class Session:
            def read(self, sql, parameters, max_rows):
                return [{'marker': '2026-11-05 10:00:00'}]
        class Driver:
            @contextmanager
            def session(self):
                yield Session()
        profile={'change_markers':{'UPDATE_TIME':'2026-11-05 09:00:00'},'marker_checked_at':'2000-01-01T00:00:00+00:00'}
        backend=SimpleNamespace(driver=Driver())
        self.assertFalse(_dameng_unchanged(backend,SimpleNamespace(physical='"S"."T"'),profile))

class DailyRecheckTests(unittest.TestCase):
    def test_expired_unchanged_profile_requires_rebuild(self):
        from data_gateway.database.aggregate_cache import refresh_expired, TableAggregateCache, _identity
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        table=SimpleNamespace(key='S.MEA',name='MEA',physical='"S"."MEA"',available=True,kind='table',row_count=100001)
        driver=SimpleNamespace(name='dameng',cache_identity=lambda:{})
        backend=SimpleNamespace(driver=driver,source_id='s',snapshot_id=None,_catalog=lambda:[table],describe_table=lambda _: {'columns':[]})
        with TemporaryDirectory() as d:
            path=Path(d)/'cache.sqlite3';cache=TableAggregateCache(path)
            from data_gateway.database.aggregate_cache import CACHE_VERSION
            cache.write(_identity(backend,table),{'cache_version':CACHE_VERSION,'row_count':100001,'columns':{},'months':{},'basis':'dameng_exact_preprocessing','built_at':'2000-01-01T00:00:00+00:00','expires_at':'2000-01-02T00:00:00+00:00','change_markers':{'UPDATE_TIME':'same'}})
            with patch('data_gateway.database.aggregate_cache._dameng_marker',return_value='same'),patch('data_gateway.database.aggregate_cache._profile', return_value={'built_at':'new','row_count':100001,'months':{}}) as build:
                refresh_expired(backend,path)
            build.assert_called_once()
            self.assertEqual(cache.read(_identity(backend,table))['built_at'],'new')

class RetryCooldownTests(unittest.TestCase):
    def test_failed_table_is_not_retried_in_next_cycle(self):
        from data_gateway.database.aggregate_cache import refresh_expired
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        table=SimpleNamespace(key='S.MEA',name='MEA',physical='"S"."MEA"',available=True,kind='table',row_count=100001)
        backend=SimpleNamespace(driver=SimpleNamespace(name='dameng',cache_identity=lambda:{}),source_id='s',snapshot_id=None,_catalog=lambda:[table],describe_table=lambda _: {'columns':[]})
        with TemporaryDirectory() as d,patch('data_gateway.database.aggregate_cache._profile',side_effect=RuntimeError('failed')) as build:
            path=Path(d)/'cache.sqlite3'
            refresh_expired(backend,path)
            refresh_expired(backend,path)
            self.assertEqual(build.call_count,1)
            refresh_expired(backend,path,force=True)
            self.assertEqual(build.call_count,2)

class ScaleBudgetTests(unittest.TestCase):
    def test_budget_scales_with_estimate_and_previous_cost(self):
        from data_gateway.database.aggregate_cache import table_build_budget
        self.assertEqual(table_build_budget(SimpleNamespace(row_count=100000)),60)
        self.assertGreater(table_build_budget(SimpleNamespace(row_count=40000000)),300)
        self.assertEqual(table_build_budget(SimpleNamespace(row_count=None)),300)
        self.assertEqual(table_build_budget(SimpleNamespace(row_count=1000000000)),1800)
        self.assertGreaterEqual(table_build_budget(SimpleNamespace(row_count=100000),{'elapsed_seconds':200}),300)

class CountWithoutTimeTests(unittest.TestCase):
    def test_table_without_time_column_can_cache_count(self):
        class Session:
            def read(self, sql, parameters, max_rows):
                return [{'n':7}]
        class Driver:
            name='dameng'
            def indexes(self,table):return []
            @contextmanager
            def session(self):yield Session()
        profile=_profile(SimpleNamespace(driver=Driver()),SimpleNamespace(physical='"S"."T"'),{'ID':'VARCHAR'})
        self.assertEqual(profile['row_count'],7)
        self.assertIsNone(profile['months']['column'])

class CacheUpdatePresentationTests(unittest.TestCase):
    def test_record_time_is_not_reported_as_modification_time(self):
        from data_gateway.database.aggregate_cache import source_update_info, CACHE_VERSION
        profile={'cache_version':CACHE_VERSION,'row_count':1,'columns':{},'months':{},'built_at':'2026-11-05T00:00:00+00:00','change_markers':{'CREATE_TIME':'2026-11-01 00:00:00'}}
        self.assertIsNone(source_update_info(profile)['data_last_updated_at'])
    def test_changed_update_marker_marks_cache_stale(self):
        from data_gateway.database.aggregate_cache import source_update_info, CACHE_VERSION
        profile={'cache_version':CACHE_VERSION,'row_count':1,'columns':{},'months':{},'built_at':'2026-11-05T00:00:00+00:00','source_changed':True,'change_markers':{'UPDATE_TIME':'2026-11-01 00:00:00'},'observed_change_markers':{'UPDATE_TIME':'2026-11-02 00:00:00'}}
        info=source_update_info(profile)
        self.assertTrue(info['cache_stale'])
        self.assertEqual(info['data_last_updated_at'],'2026-11-02 00:00:00')

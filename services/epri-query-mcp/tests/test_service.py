import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

class QueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'data.sqlite'
        with sqlite3.connect(self.path) as db:
            db.executescript('CREATE TABLE stations(ID TEXT PRIMARY KEY, NAME TEXT); CREATE TABLE readings(ID TEXT, VALUE REAL); CREATE TABLE secrets(password TEXT);')
            db.executemany('INSERT INTO stations VALUES(?,?)', [('s1','north'),('s2',"x' OR 1=1 --")])
            db.executemany('INSERT INTO readings VALUES(?,?)', [('s1',2),('s1',3),('s2',7)])
        self.assertIsNotNone(importlib.util.find_spec('epri_query'), 'Independent query package must exist')
        from epri_query.service import QueryService
        self.service=QueryService({'driver':'sqlite','data_path':str(self.path),'source_id':'synthetic','schemas':['main'],'allowed_tables':['main.stations','main.readings']})

    def test_calendar_and_clock_range_bounds(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE moments (stamp TIMESTAMP(9), clock TIME(6))')
            db.execute("INSERT INTO moments VALUES ('2024-01-01 00:00:00.000000001', '00:00:00')")
        from epri_query.service import QueryService
        exploration = QueryService(dict(driver='sqlite', data_path=str(self.path), source_id='synthetic',
                                        schemas=['main'], allowed_tables=['main.moments'])).exploration
        dates = ['2024-01-01T00:00:00.000000001', '2024-01-01T00:00:00.000000002']
        hours = ['00:00:00', '01:00:00']
        for field, valid, invalid in [('t.stamp', dates, hours), ('t.clock', hours, dates)]:
            predicate = dict(field=field, op='range', value=valid)
            request = dict(table='main.moments', columns=[field], filters=[predicate])
            ref = exploration.prepare(request)['query_ref']
            self.assertEqual(len(exploration.query(request, expected_query_ref=ref)['rows']), 1)
            for bounds in ([valid[0], valid[0]], valid[::-1]):
                predicate['value'] = bounds
                with self.assertRaises(ValueError) as unordered:
                    exploration.prepare(request)
                self.assertEqual(unordered.exception.scope['path'], '/request/filters/0/value')
                self.assertIs(unordered.exception.scope['executed'], False)
            predicate['value'] = [valid[0], invalid[1]]
            with self.assertRaises(ValueError) as caught:
                exploration.prepare(request)
            self.assertEqual(caught.exception.scope['path'], '/request/filters/0/value/1')
            self.assertFalse(caught.exception.scope['executed'])

    def test_aggregate_requires_complete_numeric_declaration(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE type_check (A POINT, B INTERVAL, C DECIMAL(12,2), D DOUBLE PRECISION)')
        from epri_query.service import QueryService
        service = QueryService(dict(driver='sqlite', data_path=str(self.path), source_id='synthetic',
                                    schemas=['main'], allowed_tables=['main.type_check']))
        for op in ('sum', 'avg'):
            for name in 'ABCD':
                request = dict(table='main.type_check', aggregates=[dict(op=op, field='t.'+name, **{'as':'n'})])
                with self.subTest(op=op, column=name):
                    reply = service.prepare_data_query(request)
                    self.assertEqual(reply['status'], 'error' if name in 'AB' else 'ok')
                    if name in 'AB':
                        self.assertIn('Numeric aggregation', reply['error']['message'])

    def test_terms_use_only_authorized_metadata_before_paging(self):
        search = self.service.search_data_catalog
        self.assertEqual(search(metadata_terms=['pass'])['data']['total'], 0)
        page = search(metadata_terms=['id'], limit=1)['data']
        self.assertEqual((page['total'], page['next_offset']), (2, 1))
        one = search(metadata_terms=['READ', 'val'], required_columns=['ID'])['data']
        self.assertEqual(one['total'], 1)
        row = one['tables'][0]
        self.assertEqual(row['table_ref'], 'main.readings')
        self.assertFalse(row['business_semantics_verified'])
        self.assertEqual(row['metadata_matches'], [
            dict(term_index=0, matched_on='table_name'),
            dict(term_index=1, matched_on='column_name', column='VALUE')])
        self.assertNotIn('metadata_matches', search()['data']['tables'][0])

    def test_column_search_filters_before_paging_and_respects_grants(self):
        search = self.service.search_data_catalog
        page = search(required_columns=['ID'], limit=1)['data']
        self.assertEqual((page['total'], page['next_offset']), (2, 1))
        result = search(required_columns=['ID', 'NAME'], limit=1)['data']
        self.assertEqual([r['table_ref'] for r in result['tables']], ['main.stations'])
        self.assertEqual(result['total'], 1)
        self.assertIsNone(result['next_offset'])
        for name in ['password', 'name', "x' OR 1=1 --"]:
            self.assertEqual(search(required_columns=[name])['data']['total'], 0)
        self.assertEqual(search(query='stations', required_columns=['VALUE'])['data']['total'], 0)

    def test_environment_guard_runs_before_any_database_access(self):
        from unittest.mock import patch
        driver = self.service.backend.driver
        with patch.object(driver, 'session') as opened, patch.object(driver, 'cache_identity') as observed:
            for name in self.service.tools:
                if name == 'describe_service':
                    continue
                with self.subTest(tool=name):
                    result = getattr(self.service, name)(expected_data_environment='live_production')
                    self.assertEqual(result['status'], 'error')
                    self.assertEqual(result['data'], {})
                    self.assertEqual(result['error']['reason'], 'data_environment_unknown')
                    self.assertIs(result['error']['scope']['executed'], False)
                    self.assertIs(result['error']['scope']['source_accessed'], False)
            opened.assert_not_called()
            observed.assert_not_called()

    def test_identity_guard_precedes_driver_and_metadata_access(self):
        from unittest.mock import patch
        from hashlib import sha256
        service = type(self.service)({**self.service.settings.model_dump(), 'data_environment':'synthetic'})
        description = service.describe_service()['data']
        guards = {'expected_data_environment': 'synthetic'}
        for field in ('source', 'service'):
            value = description[field + '_instance']
            guards['expected_' + field + '_sha256'] = sha256(json.dumps(value).encode()).hexdigest()
        self.assertEqual(description['read_constraints'], guards)
        driver = service.backend.driver
        with patch.object(driver, 'session') as opened, patch.object(driver, 'cache_identity') as observed:
            for name in service.tools:
                if name == 'describe_service':
                    continue
                for field in ('source', 'service'):
                    with self.subTest(tool=name, field=field):
                        args = {**guards, 'expected_' + field + '_sha256': '0' * 64}
                        result = getattr(service, name)(**args)
                        self.assertEqual(result['data'], {})
                        self.assertEqual(result['error']['reason'], field + '_instance_mismatch')
                        self.assertIs(result['error']['scope']['executed'], False)
                        self.assertIs(result['error']['scope']['source_accessed'], False)
            opened.assert_not_called()
            observed.assert_not_called()
        self.assertEqual(service.search_data_catalog(**guards)['status'], 'ok')

    def test_environment_guard_matching_and_mismatched_copy(self):
        service = type(self.service)({**self.service.settings.model_dump(), 'data_environment':'historical_copy'})
        result = service.search_data_catalog(expected_data_environment='live_production')
        self.assertEqual(result['error']['reason'], 'data_environment_mismatch')
        self.assertEqual(result['provenance']['data_environment'], 'historical_copy')
        self.assertEqual(result['data'], {})
        matched = service.search_data_catalog(expected_data_environment='historical_copy')
        self.assertEqual(matched['status'], 'ok')
        self.assertEqual(matched['data'], service.search_data_catalog()['data'])

    def test_source_environment_requires_explicit_configuration(self):
        from epri_query.service import QueryService
        config = self.service.settings.model_dump()
        # Neither the source ID nor the database driver establishes environment.
        unknown = self.service.describe_service()
        self.assertIsNone(unknown['data']['read_constraints'])
        self.assertEqual(unknown['data']['environment_basis'], 'not_declared')
        self.assertEqual(unknown['provenance']['data_environment'], 'unknown')
        with self.assertRaises(ValueError):
            QueryService({**config, 'data_environment': 'prod'})
        for label in ('historical_copy', 'synthetic', 'live_production'):
            service = QueryService({**config, 'data_environment': label})
            result = service.describe_service()
            constraints = result['data']['read_constraints']
            self.assertEqual(constraints['expected_data_environment'], label)
            self.assertEqual(service.search_data_catalog(**constraints)['status'], 'ok')
            self.assertEqual(result['data']['data_environment'], label)
            self.assertEqual(result['data']['environment_basis'], 'service_configuration')
            self.assertIs(result['data']['coverage_verified'], False)
            self.assertIs(result['data']['freshness_verified'], False)
            for response in (result, service.search_data_catalog(), service.describe_data_table('main.forbidden')):
                self.assertEqual(response['provenance']['data_environment'], label)

    def test_preflight_bound_to_environment_and_service(self):
        from epri_query.service import QueryService
        request = {'table': 'main.stations', 'columns': ['t.ID']}
        config = self.service.settings.model_dump()
        plan = self.service.prepare_data_query(request)['data']
        ref = plan['query_ref']
        self.assertEqual(QueryService(config).execute_data_query(request, ref)['status'], 'ok')
        for change in ({'data_environment': 'live_production'}, {'instance_id': 'other'}):
            other = QueryService({**config, **change})
            rejected = other.execute_data_query(request, ref)
            self.assertEqual(rejected['status'], 'error')
            self.assertIs(rejected['error']['scope']['executed'], False)
            self.assertEqual(rejected['data'], {})
            current = other.prepare_data_query(request)['data']
            self.assertEqual(plan['source_revision'], current['source_revision'])
            self.assertNotEqual(ref, current['query_ref'])
            self.assertEqual(other.execute_data_query(request, current['query_ref'])['status'], 'ok')

    def test_authorization(self):
        tables=self.service.search_data_catalog()['data']['tables']
        self.assertEqual({t['table_ref'] for t in tables},{'main.stations','main.readings'})
        self.assertEqual(self.service.execute_data_query({'table':'main.secrets'})['status'],'error')
        self.assertEqual(self.service.execute_data_query({'table':'main.stations; DROP TABLE stations'})['status'],'error')

    def test_join_aggregation_and_fingerprint(self):
        request={'table':'main.stations','columns':['t.NAME'],'joins':[{'table':'main.readings','alias':'r','left':'t.ID','right':'r.ID','kind':'inner'}],'group_by':['t.NAME'],'aggregates':[{'op':'sum','field':'r.VALUE','as':'total'}]}
        prepared=self.service.prepare_data_query(request)
        self.assertEqual(prepared['status'],'ok',prepared)
        result=self.service.execute_data_query(request,prepared['data']['query_ref'])
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(sorted(r['total'] for r in result['data']['rows']),[5,7])
        request['limit']=1
        self.assertEqual(self.service.execute_data_query(request,prepared['data']['query_ref'])['status'],'error')

    def test_bound_values_and_truncation(self):
        q={'table':'main.stations','columns':['t.ID'],'filters':[{'field':'t.NAME','op':'eq','value':"x' OR 1=1 --"}]}
        self.assertEqual(self.service.execute_data_query(q)['data']['rows'],[{'t.ID':'s2'}])
        result=self.service.execute_data_query({'table':'main.stations','limit':1})['data']
        self.assertTrue(result['truncated'])
        self.assertFalse(result['whole_result_returned'])

    def test_in_filter_is_bounded_bound_and_pinned(self):
        values = ["x' OR 1=1 --", 'absent', 'absent']
        query = {'table':'main.stations', 'columns':['t.ID'],
                 'filters':[{'field':'t.NAME', 'op':'in', 'value':values}]}
        plan = self.service.prepare_data_query(query)
        self.assertEqual(plan['status'], 'ok')
        ref = plan['data']['query_ref']
        self.assertEqual(self.service.execute_data_query(query, ref)['data']['rows'], [{'t.ID':'s2'}])
        values.append('north')
        self.assertEqual(self.service.execute_data_query(query, ref)['status'], 'error')
        for invalid in ([], 'north', [None], [1,None], list(range(101))):
            query['filters'][0]['value'] = invalid
            self.assertEqual(self.service.prepare_data_query(query)['status'], 'error')
            self.assertEqual(self.service.execute_data_query(query)['status'], 'error')
        query['filters'][0]['value'] = ['north'] * 100
        self.assertEqual(self.service.execute_data_query(query)['data']['rows'], [{'t.ID':'s1'}])
        query['filters'] *= 2
        self.assertEqual(self.service.prepare_data_query(query)['status'], 'error')

    def test_invalid_queries(self):
        for q in [{'table':'main.stations','sql':'DELETE FROM stations'}, {'table':'main.stations','limit':True}, {'table':'main.stations','columns':['t.password']}, {'table':'main.stations','joins':[{'table':'main.secrets','alias':'r','left':'t.ID','right':'r.password','kind':'inner'}]}]:
            self.assertEqual(self.service.execute_data_query(q)['status'],'error',q)

    def test_native_timeout(self):
        from epri_query.errors import SourceError
        driver=self.service.backend.driver
        with self.assertRaises(SourceError) as error:
            with driver.session(timeout=.001) as session:
                session.read('SELECT sum(a.x*b.x) FROM (WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<10000) SELECT x FROM n) a CROSS JOIN (WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<10000) SELECT x FROM n) b',max_rows=1)
        self.assertEqual(error.exception.reason,'query_timeout')

    def test_no_gateway_imports(self):
        import epri_query
        for p in Path(epri_query.__file__).parent.rglob('*.py'):
            self.assertNotRegex(p.read_text(),r'(?:from|import)\s+data_gateway')

if __name__=='__main__':unittest.main()

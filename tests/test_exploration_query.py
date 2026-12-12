import test_database_backend
import unittest
import sqlite3
from data_gateway.database.exploration import Exploration

class ExplorationTests(unittest.TestCase):
    def setUp(self):
        test_database_backend.DatabaseBackendTests.setUp(self); self.e=Exploration(self.backend)
        with sqlite3.connect(self.path) as c:
            c.executescript("CREATE TABLE LINKS (ID TEXT, KIND TEXT); INSERT INTO LINKS VALUES ('001','a'),('001','b'),('002','a');")
    def test_calendar_and_clock_range_bounds(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE moments (stamp TIMESTAMP(9), clock TIME(6))')
            db.execute("INSERT INTO moments VALUES ('2024-01-01 00:00:00.000000001', '00:00:00')")
        exploration = self.e
        dates = ['2024-01-01T00:00:00.000000001', '2024-01-01T00:00:00.000000002']
        hours = ['00:00:00', '01:00:00']
        for field, valid, invalid in [('t.stamp', dates, hours), ('t.clock', hours, dates)]:
            predicate = dict(field=field, op='range', value=valid)
            request = dict(table='main.moments', columns=[field], filters=[predicate])
            ref = exploration.prepare(request)['query_ref']
            self.assertEqual(len(exploration.query(request, expected_query_ref=ref)['rows']), 1)
            predicate['value'] = [valid[0], invalid[1]]
            with self.assertRaises(ValueError) as caught:
                exploration.prepare(request)
            self.assertEqual(caught.exception.scope['path'], '/request/filters/0/value/1')
            self.assertFalse(caught.exception.scope['executed'])

    def test_aggregate_requires_complete_numeric_declaration(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE type_check (A POINT, B INTERVAL, C DECIMAL(12,2), D DOUBLE PRECISION)')
        for op in ('sum', 'avg'):
            for name in 'ABCD':
                request = dict(table='main.type_check', aggregates=[dict(op=op, field='t.'+name, **{'as':'n'})])
                with self.subTest(op=op, column=name):
                    if name in 'AB':
                        with self.assertRaisesRegex(ValueError, 'Numeric aggregation'):
                            self.e.prepare(request)
                    else:
                        self.assertFalse(self.e.prepare(request)['query_executed'])

    def test_prepare_and_bound_filter(self):
        q={'table':'OBJECTS','columns':['t.ID'],'filters':[{'field':'t.NOTE','op':'eq','value':"x' OR 1=1 --"}]}
        p=self.e.prepare(q)
        self.assertEqual(self.e.query(q,expected_query_ref=p['query_ref'])['rows'],[{'t.ID':'003'}])
        with self.assertRaises(ValueError):self.e.query({**q,'limit':2},expected_query_ref=p['query_ref'])
    def test_join_count_and_truncation(self):
        q={'table':'OBJECTS','joins':[{'table':'LINKS','alias':'l','left':'t.ID','right':'l.ID','kind':'left'}],
           'group_by':['t.ID'],'aggregates':[{'op':'count','field':'l.KIND','as':'n'}],'limit':2}
        r=self.e.query(q)
        self.assertEqual(r['rows'],[{'t.ID':'001','n':2},{'t.ID':'002','n':1}]);self.assertTrue(r['truncated'])
        self.assertFalse(r['business_semantics_verified'])
    def test_invalid_field_operation_and_unverified_numeric(self):
        for q in [{'table':'OBJECTS','columns':['t.ID; DROP TABLE OBJECTS']},
                  {'table':'OBJECTS','aggregates':[{'op':'random','field':'t.ID','as':'n'}]},
                  {'table':'OBJECTS','aggregates':[{'op':'sum','field':'t.VALUE','as':'n'}]}]:
            with self.assertRaises(ValueError):self.e.prepare(q)
    def test_profile_and_relation_samples(self):
        p=self.e.profile('OBJECTS',['NOTE'],sample_rows=2)
        self.assertEqual(p['columns'][0]['null_count'],1);self.assertTrue(p['sample_truncated'])
        r=self.e.check_relation('OBJECTS','ID','LINKS','ID',sample_rows=3)
        self.assertEqual(r['multiple_match_keys'],1);self.assertEqual(r['unmatched_keys'],1)
        self.assertFalse(r['whole_table_verified'])

    def test_profile_does_not_sort_whole_table_for_a_tiny_sample(self):
        statements=[]
        from contextlib import contextmanager
        original=self.backend.driver.session
        @contextmanager
        def trace():
            with original() as session:
                session.connection.set_trace_callback(statements.append)
                yield session
        self.backend.driver.session=trace
        result=self.e.profile('OBJECTS',['ID'],sample_rows=2)
        selects=[q for q in statements if q.startswith('SELECT ') and 'FROM main."OBJECTS"' in q]
        self.assertTrue(selects,statements)
        self.assertTrue(all('ORDER BY' not in q for q in selects),selects)
        self.assertIn('physical',result['sampling'])
        self.assertFalse(result['whole_table_verified'])

    def test_prepare_reports_actual_sqlite_plan_without_executing_query(self):
        q={'table':'LINKS','columns':['t.ID','t.KIND'],'limit':2}
        result=self.e.prepare(q)
        self.assertIn('execution_plan',result)
        self.assertFalse(result['query_executed'])
        self.assertTrue(result['execution_plan']['full_scan'])
        self.assertTrue(result['execution_plan']['temporary_sort'])

    def test_large_scan_is_informational_and_agent_can_still_execute(self):
        from dataclasses import replace
        self.backend._catalog()
        self.backend._tables=[replace(t,row_count=1000000) if t.name=='LINKS' else t for t in self.backend._tables]
        q={'table':'LINKS','columns':['t.ID'],'limit':2}
        plan=self.e.prepare(q)
        self.assertTrue(plan['execution_allowed'])
        self.assertEqual(plan['scan_risk'],'high')
        self.assertTrue(plan['next_actions'])
        result=self.e.query(q,plan['query_ref'])
        self.assertEqual(result['returned_rows'],2)
        q={'table':'OBJECTS','columns':['t.ID'],'filters':[{'field':'t.ID','op':'eq','value':'001'}],'limit':2}
        self.assertTrue(self.e.prepare(q)['execution_allowed'])

    def test_nested_unknown_attribute_has_exact_path(self):
        from data_gateway.contracts import ArgumentRejection
        with self.assertRaises(ArgumentRejection) as caught:
            self.e.query({'table':'OBJECTS','order_by':['t.ID']})
        self.assertEqual(caught.exception.scope['path'],'/request/order_by')
        self.assertFalse(caught.exception.scope['executed'])

    def test_unknown_base_and_join_tables_have_nested_paths(self):
        from data_gateway.contracts import ArgumentRejection
        for q,path in [({'table':'MISSING'},'/request/table'),
            ({'table':'OBJECTS','joins':[{'table':'MISSING','alias':'l','left':'t.ID','right':'l.ID','kind':'left'}]},'/request/joins/0/table')]:
            with self.assertRaises(ArgumentRejection) as caught:
                self.e.prepare(q)
            self.assertEqual(caught.exception.scope['path'],path)

    def test_query_timeout_names_index_fields_and_marks_executed(self):
        from contextlib import contextmanager
        from data_gateway.database.source_access import DatabaseSourceAccess
        from data_gateway.measurement import SourceError
        with sqlite3.connect(self.path) as connection:
            connection.execute('CREATE TABLE MEA (ID TEXT, MEAS_TYPE TEXT, DATASOURCE_ID TEXT, CREATE_TIME TIMESTAMP)')
            connection.execute('CREATE INDEX idx_time ON MEA(CREATE_TIME, ID)')
            connection.execute('CREATE INDEX idx_tool ON MEA(ID, MEAS_TYPE, DATASOURCE_ID, CREATE_TIME)')
            connection.execute("INSERT INTO MEA VALUES ('0101110000','11012001','0021110000','2024-01-01 00:00:00.000000')")
        original = self.backend.driver.session
        @contextmanager
        def fail_scan(timeout=None):
            with original(timeout=timeout) as session:
                read = session.read
                def guarded(sql, parameters=(), max_rows=1000):
                    if sql.lstrip().upper().startswith('SELECT COUNT('):
                        raise SourceError('query_timeout', 'Database query exceeded the time budget; inspect prepare_data_query and narrow indexed keys/time range')
                    return read(sql, parameters, max_rows)
                session.read = guarded
                yield session
        self.backend.driver.session = fail_scan
        request = {'table': 'MEA', 'columns': [], 'aggregates': [
            {'op': 'count', 'field': 't.ID', 'as': 'n'},
            {'op': 'min', 'field': 't.CREATE_TIME', 'as': 'mn'},
            {'op': 'max', 'field': 't.CREATE_TIME', 'as': 'mx'}], 'limit': 5}
        response = DatabaseSourceAccess(self.backend).response('semantic_exploration_query', self.e.query, request=request)
        self.assertEqual(response['status'], 'error')
        gap = response['gaps'][0]
        self.assertEqual(gap['reason'], 'query_timeout')
        self.assertTrue(gap['scope']['executed'])
        self.assertFalse(gap['scope']['retry_same_request'])
        self.assertEqual(gap['scope']['query_timeout_seconds'], 20)
        self.assertEqual(gap['scope']['fields'], ['ID', 'MEAS_TYPE', 'DATASOURCE_ID', 'CREATE_TIME'])
        self.assertEqual(gap['scope']['required_equality'], ['ID'])
        self.assertEqual(gap['scope']['time_column'], 'CREATE_TIME')
        self.assertFalse(gap['scope']['time_predicate_seeks'])
        self.assertIn('必须先等值约束 ID', gap['message'])
        self.assertIn('只写 CREATE_TIME 范围不能走索引', gap['message'])
        self.assertNotIn('narrow indexed keys', gap['message'])
        suggestion = gap['scope']['suggested_request']
        self.assertEqual(suggestion['filters'][0], {'field': 't.ID', 'op': 'eq', 'value': '0101110000'})
        self.assertEqual(suggestion['filters'][-1], {'field': 't.CREATE_TIME', 'op': 'range',
            'value': ['2024-01-01 00:00:00.000000', '2024-01-02 00:00:00.000000']})
        self.assertIn('COUNT("t"."ID")', gap['scope']['statement'])
        narrowed = {**request, 'filters': [{'field': 't.ID', 'op': 'eq', 'value': '0101110000'}]}
        narrowed_gap = DatabaseSourceAccess(self.backend).response('semantic_exploration_query', self.e.query, request=narrowed)['gaps'][0]
        self.assertEqual(narrowed_gap['scope']['required_equality'], ['MEAS_TYPE'])
        self.assertTrue(narrowed_gap['scope']['executed'])

    def test_aggregate_projection_has_recovery_details(self):
        from data_gateway.contracts import ArgumentRejection
        with self.assertRaises(ArgumentRejection) as caught:
            self.e.prepare({'table':'OBJECTS','columns':['t.ID'],'aggregates':[{'op':'count','field':'t.ID','as':'n'}]})
        self.assertEqual(caught.exception.scope['path'],'/request/columns')
        self.assertEqual(caught.exception.scope['example'],[])

    def test_declared_only_table_preserves_recovery_for_base_and_join(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from data_gateway.contracts import ArgumentRejection
        for q,path in [({'table':'DECLARED_ONLY'},'/request/table'),
            ({'table':'OBJECTS','joins':[{'table':'DECLARED_ONLY','alias':'l','left':'t.ID','right':'l.ID','kind':'left'}]},'/request/joins/0/table')]:
            with patch.object(self.backend,'_declaration',return_value=SimpleNamespace(key='main.DECLARED_ONLY')):
                with self.assertRaises(ArgumentRejection) as caught:
                    self.e.prepare(q)
            self.assertEqual(caught.exception.scope['path'],path)
            self.assertEqual(caught.exception.scope['next_action']['tool'],'describe_data_table')
            self.assertFalse(caught.exception.scope['executed'])

    def test_connection_identity_alone_cannot_pin_a_changing_table(self):
        from unittest.mock import patch
        driver = self.backend.driver
        request = {'table': 'LINKS', 'columns': ['t.ID']}
        with patch.object(driver, 'name', 'dameng'), patch.object(
            driver, 'cache_identity', return_value={'server': 'fixed'}
        ), patch.object(driver, 'query_plan', None):
            plan = self.e.prepare(request)
            with sqlite3.connect(self.path) as db:
                db.executescript('DROP TABLE LINKS; CREATE TABLE LINKS (ID TEXT PRIMARY KEY, KIND TEXT);')
            with self.assertRaisesRegex(ValueError, 'prepare again'):
                self.e.query(request, plan['query_ref'])
            fresh = self.e.prepare(request)
            self.assertNotEqual(plan['query_ref'], fresh['query_ref'])
            self.assertEqual(self.e.query(request, fresh['query_ref'])['rows'], [])

    def test_missing_join_field_recovers_from_the_join_target_only(self):
        from data_gateway.contracts import ArgumentRejection
        request = {'table': 'OBJECTS', 'joins': [
            {'table': 'LINKS', 'alias': 'l', 'left': 't.ID', 'right': 'l.MISSING', 'kind': 'left'}]}
        with self.assertRaises(ArgumentRejection) as rejected:
            self.e.prepare(request)
        self.assertEqual(rejected.exception.scope['path'], '/request/joins/0/right')
        self.assertEqual(rejected.exception.scope['next_action']['arguments'], {'table': 'main.LINKS'})

    def test_key_check_only_uses_declared_single_column_keys(self):
        request = {'table': 'OBJECTS', 'joins': [
            {'table': 'LINKS', 'alias': 'l', 'left': 't.ID', 'right': 'l.ID', 'kind': 'left'}],
            'aggregates': [{'op': 'count', 'field': '*', 'as': 'n'}]}
        review = self.e.prepare(request)['join_review']
        self.assertEqual(review['unchecked_aliases'], ['l'])
        self.assertEqual(review['single_key_fields'], {'t': 't.ID'})
        probe = {**request, **review['key_check_projection']}
        result = self.e.query(probe, self.e.prepare(probe)['query_ref'])
        self.assertEqual(result['join_review']['observed_key_counts'],
                         {'t': {'null_key_rows': 0, 'repeated_nonnull_rows': 1}})
        self.assertFalse(result['join_review']['cardinality_verified'])
        self.assertNotIn('join_review', self.e.prepare({'table': 'LINKS'}))

    def test_composite_probe_returns_one_summary_including_empty_scope(self):
        with sqlite3.connect(self.path) as db:
            db.executescript("""
                CREATE TABLE PAIRS(A TEXT, B INTEGER, PRIMARY KEY(A,B));
                INSERT INTO PAIRS VALUES ('x',1),('x',2),('y',1);
            """)
        query = {'table':'PAIRS', 'joins': [
            {'table':'PAIRS','alias':'peer','left':'t.A','right':'peer.A','kind':'inner'}]}
        review = self.e.prepare(query)['join_review']
        probe = {**query, **review['composite_key_projections']['t']}
        result = self.e.query(probe, self.e.prepare(probe)['query_ref'])
        self.assertEqual(result['rows'], [{'joined_rows':5, 't_nonnull':5, 't_distinct':3}])
        self.assertEqual(result['join_review']['observed_key_counts']['t']['repeated_nonnull_rows'], 2)
        probe['filters'] = [{'field':'t.A','op':'eq','value':'absent'}]
        empty = self.e.query(probe, self.e.prepare(probe)['query_ref'])
        self.assertEqual(empty['rows'], [{'joined_rows':0, 't_nonnull':0, 't_distinct':0}])
        with self.assertRaises(ValueError):
            self.e.prepare({**probe, 'join_key_check':['t.A','peer.B']})

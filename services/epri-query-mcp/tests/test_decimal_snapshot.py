import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from epri_query.service import QueryService


class DecimalSnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'snapshot.sqlite'
        schema = {'columns': [
            {'name': 'a', 'type_name': 'NUMBER(38,18)'},
            {'name': 'b', 'type_name': ' decimal (38, 18) '},
            {'name': 'c', 'type_name': 'NUMERIC'},
            {'name': 'code', 'type_name': 'NUMBER_CODE'},
        ]}
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE _dg_tables(source_schema,source_table,physical_name,storage,category,imported,row_count,schema_json)')
            db.execute("INSERT INTO _dg_tables VALUES ('main','x','x','metadata','test',1,4,?)", (json.dumps(schema),))
            db.execute('CREATE TABLE x(a TEXT,b TEXT,c TEXT,code TEXT)')
            for value in ['10', '2', '2.00', '2.000000000000000001']:
                db.execute('INSERT INTO x VALUES (?,?,?,?)', [value]*4)
        self.engine = QueryService(dict(driver='sqlite', data_path=str(path), source_id='synthetic',
                                        schemas=['main'], allowed_tables=['main.x'])).exploration

    def run_query(self, **kwargs):
        request = dict(table='main.x', **kwargs)
        ref = self.engine.prepare(request)['query_ref']
        return self.engine.query(request, expected_query_ref=ref)['rows']

    def test_numeric_order_filter_and_groups(self):
        for name in 'abc':
            key = 't.' + name
            with self.subTest(name=name):
                rows = self.run_query(columns=[key], filters=[dict(field=key, op='gt', value='2')])
                self.assertEqual([r[key] for r in rows], ['2.000000000000000001', '10'])
                rows = self.run_query(group_by=[key], aggregates=[{'field':'*', 'op':'count', 'as':'n'}])
                self.assertEqual([r['n'] for r in rows], [2, 1, 1])
                rows = self.run_query(aggregates=[{'field':key, 'op':op, 'as':op} for op in ('max','count_distinct')])
                self.assertEqual(rows, [{'max':'10', 'count_distinct':3}])
                rows = self.engine.backend.query_records('main.x', columns=[name], filters={name:'2'})['rows']
                self.assertEqual(len(rows), 2)
        self.assertEqual(self.run_query(columns=['t.code'])[0]['t.code'], '10')

    def test_exact_bounds_and_membership(self):
        key = 't.a'
        bounds = ['2.000000000000000001', '10']
        for op, value in [('range', bounds), ('in', bounds[:1])]:
            request = dict(table='main.x', columns=[key], filters=[dict(field=key, op=op, value=value)])
            plan = self.engine.prepare(request)
            self.assertIn('decimal strings', ' '.join(plan['warnings']))
            self.assertEqual(self.engine.query(request, expected_query_ref=plan["query_ref"])["rows"], [{key: bounds[0]}])

    def test_lexical_plan_requires_new_approval(self):
        request = dict(table='main.x', columns=['t.a'])
        with patch('epri_query.database.exploration.decimal_text_columns', return_value=set()):
            old = self.engine.prepare(request)['query_ref']
        with self.assertRaisesRegex(ValueError, 'prepare again'):
            self.engine.query(request, expected_query_ref=old)

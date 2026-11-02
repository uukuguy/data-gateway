import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver


class ReadonlySQLTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'data.sqlite'
        with sqlite3.connect(self.path) as c:
            c.executescript("""CREATE TABLE ITEMS(ID TEXT PRIMARY KEY,KIND TEXT,VALUE REAL);
            INSERT INTO ITEMS VALUES('001','a',2),('002','a',4),('003','b',9);
            CREATE TABLE LOOKUP(KIND TEXT,NAME TEXT);
            INSERT INTO LOOKUP VALUES('a','甲'),('b','乙');
            CREATE TABLE UNBOUND(SECRET TEXT); INSERT INTO UNBOUND VALUES('not authorized');""")
        self.backend=DatabaseBackend(SQLiteDriver(self.path),source_id='fixture',schemas=['main'])

    def service(self):
        from data_gateway.database.readonly_sql import ReadonlySQL
        return ReadonlySQL(self.backend)

    def test_execute_and_fetch_keep_statement_and_plan_locally(self):
        import json
        from data_gateway.diagnostic_reader import read_diagnostics
        from data_gateway.diagnostics import Diagnostics
        from data_gateway.measurement import SourceError
        statement = 'SELECT ID FROM i WHERE ID != :secret ORDER BY ID'
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Diagnostics(Path(root)/'calls.jsonl')
            try:
                with diagnostics.call('execute_readonly_sql', {'task_id':'summer', 'run_id':'r1'}) as trace:
                    result = self.service().query(statement, {'i':'main.ITEMS'}, {'secret':'do-not-log-me'})
                text = diagnostics.path.read_text()
                self.assertIn(statement, text)
                self.assertIn('main.ITEMS', text)
                self.assertNotIn('do-not-log-me', text)
                self.assertEqual(result['returned_rows'], 3)
                self.assertTrue(any('index_use' in warning for warning in result['warnings']))
                finished = [json.loads(line) for line in text.splitlines() if json.loads(line).get('event')=='finished']
                stages = [row['stage'] for row in finished if str(row.get('stage','')).startswith('sql.')]
                self.assertEqual(stages, ['sql.plan', 'sql.execute', 'sql.fetch'])
                recorded = {row['stage']: row for row in finished if row.get('stage') in {'sql.plan','sql.execute'}}
                for stage in ('sql.plan', 'sql.execute'):
                    self.assertEqual(recorded[stage]['sql'], statement)
                    self.assertEqual(recorded[stage]['tables'], ['main.ITEMS'])
                    self.assertIsInstance(recorded[stage]['full_scan'], bool)
                    self.assertIsInstance(recorded[stage]['plan'], list)
                    self.assertTrue(recorded[stage]['plan'])
                fetch = next(row for row in finished if row.get('stage')=='sql.fetch')
                self.assertEqual(fetch['row_count'], 3)
                self.assertNotIn('sql', fetch)
                self.assertEqual(fetch['status'], 'ok')
                self.assertTrue(all(row['parent_span_id']==trace['span_id'] for row in finished if row.get('stage')))
                published = json.dumps(read_diagnostics(diagnostics.path, 'summer', 'r1'), ensure_ascii=False)
                self.assertNotIn(statement, published)
                self.assertNotIn('main.ITEMS', published)
                self.assertNotIn('do-not-log-me', published)
            finally:
                diagnostics.close()
        slow = DatabaseBackend(SQLiteDriver(self.path, timeout=0.05), source_id='fixture', schemas=['main'])
        from data_gateway.database.readonly_sql import ReadonlySQL
        with tempfile.TemporaryDirectory() as root:
            diagnostics = Diagnostics(Path(root)/'calls.jsonl')
            try:
                with diagnostics.call('execute_readonly_sql', {'task_id':'summer', 'run_id':'r2'}):
                    with self.assertRaises(SourceError) as caught:
                        ReadonlySQL(slow).query(
                            'WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c LIMIT 100000000) SELECT max(x) FROM c',
                            {'i':'main.ITEMS'})
                self.assertEqual(caught.exception.reason, 'query_timeout')
                finished = [json.loads(line) for line in diagnostics.path.read_text().splitlines()
                            if json.loads(line).get('event')=='finished' and str(json.loads(line).get('stage','')).startswith('sql.')]
                failed = [row for row in finished if row.get('status')=='failed']
                self.assertEqual(len(failed), 1)
                self.assertEqual(failed[0]['error_code'], 'query_timeout')
                self.assertIn(failed[0]['stage'], {'sql.execute', 'sql.fetch'})
                self.assertIn('UNION ALL', failed[0]['sql'])
                self.assertNotIn('100000000', json.dumps(read_diagnostics(diagnostics.path, 'summer', 'r2')))
            finally:
                diagnostics.close()

    def test_native_cte_windows_nested_query_and_parameters(self):
        service=self.service();tables={'items':'main.ITEMS','labels':'main.LOOKUP'}
        sql='''WITH selected AS (SELECT * FROM items WHERE VALUE >= :minimum)
            SELECT s.ID,l.NAME,SUM(s.VALUE) OVER(PARTITION BY s.KIND) AS total,
                   ROW_NUMBER() OVER(ORDER BY s.ID) AS rn
            FROM selected s JOIN labels l ON s.KIND=l.KIND
            WHERE s.ID IN (SELECT ID FROM items) ORDER BY s.ID'''
        plan=service.prepare(sql,tables,{'minimum':3})
        self.assertFalse(plan['query_executed'])
        result=service.query(sql,tables,{'minimum':3},expected_query_ref=plan['query_ref'])
        self.assertEqual(result['rows'],[['002','甲',4.0,1],['003','乙',9.0,2]])
        self.assertTrue(result['whole_result_returned'])
        self.assertEqual(result['row_format'],'array')
        self.assertTrue(result['accessed_tables'])

    def test_bound_values_are_not_sql_and_semicolon_literal_is_valid(self):
        s=self.service();tables={'i':'main.ITEMS'}
        result=s.query('SELECT ID,? AS literal FROM i WHERE ID=?',tables,['text; literal',"001' OR 1=1 --"])
        self.assertEqual(result['rows'],[])
        result=s.query("SELECT ID,';not a second statement' AS literal FROM i WHERE ID=:id",tables,{'id':'001'})
        self.assertEqual(result['rows'][0][0],'001')

    def test_writes_external_access_multiple_statements_and_unbound_reads_rejected(self):
        from data_gateway.measurement import SourceError
        s=self.service();before=hashlib.sha256(self.path.read_bytes()).hexdigest()
        cases=['DELETE FROM i','WITH x AS (SELECT 1) DELETE FROM i','WITH x AS (SELECT 1) DELETE FROM main.ITEMS',
            'SELECT * FROM main.UNBOUND','SELECT * FROM sqlite_master',
            "SELECT load_extension('anything')",'SELECT * FROM i; DROP TABLE i',
            "ATTACH DATABASE '/tmp/no-such-test.sqlite' AS external",'PRAGMA query_only=OFF']
        for sql in cases:
            with self.subTest(sql=sql),self.assertRaises((ValueError,SourceError)):
                s.query(sql,{'i':'main.ITEMS'})
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(),before)

    def test_duplicate_column_names_preserved_and_rows_bounded(self):
        s=self.service()
        r=s.query('SELECT a.ID,b.ID FROM a CROSS JOIN b ORDER BY a.ID,b.ID',{'a':'ITEMS','b':'ITEMS'},max_rows=2)
        self.assertEqual(r['columns'],['ID','ID'])
        self.assertEqual(r['rows'],[['001','001'],['001','002']])
        self.assertTrue(r['truncated']);self.assertFalse(r['whole_result_returned'])
        self.assertIn('max_rows',r['truncation_reasons'])

    def test_unknown_bindings_invalid_parameters_and_fingerprint_changes(self):
        s=self.service()
        with self.assertRaises(ValueError):s.prepare('SELECT * FROM i',{'i':'MISSING'})
        with self.assertRaises(ValueError):s.prepare('SELECT :n',{}, {'n':float('nan')})
        with self.assertRaises(ValueError):s.prepare('SELECT 1',{'a':'ITEMS','A':'LOOKUP'})
        first=s.prepare('SELECT ID FROM i WHERE ID=:id',{'i':'ITEMS'},{'id':'001'})
        with self.assertRaises(ValueError):
            s.query('SELECT ID FROM i WHERE ID=:id',{'i':'ITEMS'},{'id':'002'},expected_query_ref=first['query_ref'])

    def test_more_than_two_joins_and_union_are_native_sql(self):
        r=self.service().query('''SELECT a.ID FROM a JOIN b ON a.ID=b.ID JOIN c ON b.ID=c.ID
            JOIN d ON c.ID=d.ID WHERE a.ID='001' UNION ALL SELECT 'extra' ''',
            {k:'ITEMS' for k in 'abcd'})
        self.assertEqual(r['rows'],[['001'],['extra']])

    def test_result_byte_limit_and_recursive_query_timeout(self):
        from data_gateway.measurement import SourceError
        s=self.service()
        r=s.query("WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x WHERE n<100) SELECT printf('%050000d',n) FROM x",{},max_rows=100)
        self.assertTrue(r['truncated']);self.assertIn('max_result_bytes',r['truncation_reasons'])
        self.backend.driver.timeout=.005
        with self.assertRaises(SourceError) as caught:
            s.query('WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x) SELECT SUM(n) FROM x',{})
        self.assertEqual(caught.exception.reason,'query_timeout')

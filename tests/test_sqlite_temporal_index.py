import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver, DBAPISession


class TemporalIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'source.sqlite'
        with sqlite3.connect(self.path) as c:
            c.executescript('CREATE TABLE readings(TIME DATETIME,ID TEXT,VALUE TEXT,PRIMARY KEY(TIME,ID));')
            c.executemany('INSERT INTO readings VALUES(?,?,?)',[
                ('2025-06-01 00:00:00','a','1'),('2025-06-01T00:00:00.500000','a','2'),
                ('2025-06-01T08:00:01+08:00','a','3'),('2025-06-02 00:00:00','a','4')])
        self.backend=DatabaseBackend(SQLiteDriver(self.path),schemas=['main'])

    def query(self, accelerated):
        return self.backend.query_records('readings',filters={'ID':'a','TIME':{'op':'range','value':[
            '2025-06-01 00:00:00','2025-06-01 00:00:02']}},limit=20,_temporal_index=accelerated)

    def test_accelerator_preserves_offset_fractional_semantics_and_uses_index(self):
        expected=self.query(False)['rows'];sqls=[];original=DBAPISession.read
        def read(session, sql, parameters=(), max_rows=1000):
            if 'SELECT "TIME","ID","VALUE"' in sql:sqls.append((sql,parameters))
            return original(session,sql,parameters,max_rows)
        with patch.object(DBAPISession,'read',read):actual=self.query(True)['rows']
        self.assertEqual(actual,expected);self.assertEqual(len(actual),3)
        sql,params=sqls[-1]
        with self.backend.driver.session() as session:
            plan=session.connection.execute('EXPLAIN QUERY PLAN '+sql,params).fetchall()
        self.assertTrue(any('SEARCH' in row[3] for row in plan),plan)

    def test_new_source_time_invalidates_key_cache(self):
        self.assertEqual(len(self.query(True)['rows']),3)
        with sqlite3.connect(self.path) as c:c.execute("INSERT INTO readings VALUES('2025-06-01 00:00:01.500000','a','5')")
        self.assertEqual(len(self.query(True)['rows']),4)

    def test_excessive_time_cardinality_falls_back_without_dropping_rows(self):
        with patch.object(self.backend.driver,'temporal_key_limit',2):
            self.assertEqual(self.query(True)['rows'],self.query(False)['rows'])

    def test_mutation_during_accelerated_read_is_rejected(self):
        from data_gateway.measurement import SourceError
        self.query(True)
        original=DBAPISession.read
        def mutate(session, sql, parameters=(), max_rows=1000):
            result=original(session,sql,parameters,max_rows)
            if 'SELECT "TIME","ID","VALUE"' in sql:
                with sqlite3.connect(self.path) as c:c.execute("INSERT INTO readings VALUES('2025-06-01 00:00:01.5','b','9')")
            return result
        with patch.object(DBAPISession,'read',mutate):
            with self.assertRaises(SourceError) as caught:self.query(True)
        self.assertEqual(caught.exception.reason,'source_changed')

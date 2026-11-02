import sqlite3
import tempfile
import unittest
from pathlib import Path

from data_gateway.database.access_indexes import access_index_columns, ensure_database_access_indexes


class AccessIndexTests(unittest.TestCase):
    def test_metric_and_weather_indexes_follow_tool_predicates(self):
        self.assertEqual(access_index_columns(['CREATE_TIME', 'ID', 'MEAS_TYPE', 'DATASOURCE_ID', 'V00']),
                         [('ID', 'MEAS_TYPE', 'DATASOURCE_ID', 'CREATE_TIME')])
        self.assertEqual(access_index_columns(['ID', 'DATE_TIME', 'DATASOURCE_ID', 'TEMPERATURE']),
                         [('ID', 'DATE_TIME', 'DATASOURCE_ID')])
        self.assertEqual(access_index_columns(['ID', 'NAME']), [])

    def test_existing_snapshot_gains_tool_index_without_dropping_the_old_one(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'data.sqlite'
            with sqlite3.connect(path) as connection:
                connection.execute('CREATE TABLE measure (CREATE_TIME TEXT, DATASOURCE_ID TEXT, ID TEXT, MEAS_TYPE TEXT)')
                connection.execute('CREATE INDEX idx_measure ON measure(CREATE_TIME, DATASOURCE_ID, ID, MEAS_TYPE)')
                created = ensure_database_access_indexes(connection)
                self.assertEqual(created, ['measure'])
                names = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='measure'")]
                self.assertIn('idx_measure', names)
                self.assertIn('idx_tool_measure', names)
                plan = connection.execute(
                    "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM measure WHERE ID=? AND MEAS_TYPE=?", ('g', 'p')).fetchall()
                self.assertTrue(any('idx_tool_measure' in str(row) for row in plan))
                self.assertEqual(ensure_database_access_indexes(connection), [])

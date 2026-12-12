"""Changing SQLite evidence must never be returned under the previous query binding."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from epri_query.database.drivers import DBAPISession, SQLiteDriver
from epri_query.service import QueryService


class RevisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "measurements.db"
        self.writer = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.writer.close)
        self.writer.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE readings(ID INTEGER PRIMARY KEY, VALUE INTEGER);
            INSERT INTO readings VALUES(1, 12), (2, 30);
            PRAGMA wal_checkpoint(TRUNCATE);
        """)
        self.service = QueryService(
            dict(
                driver="sqlite",
                source_id="synthetic",
                data_path=str(self.path),
                schemas=["main"],
                allowed_tables=["main.readings"],
            )
        )
        self.request = dict(table="main.readings", columns=["t.ID", "t.VALUE"])
        self.ref = self.prepare()

    def prepare(self):
        return self.service.prepare_data_query(self.request)["data"]["query_ref"]

    def update(self):
        before = self.path.stat()
        self.writer.execute("UPDATE readings SET VALUE=VALUE+1 WHERE ID=1")
        self.assertEqual(before.st_mtime_ns, self.path.stat().st_mtime_ns)
        self.assertEqual(before.st_size, self.path.stat().st_size)

    def test_wal_commit_invalidates_old_binding_before_read(self):
        self.update()
        result = self.service.execute_data_query(self.request, self.ref)
        self.assertEqual(result["status"], "error")
        self.assertIs(result["error"]["scope"]["executed"], False)
        self.assertEqual(result["data"], {})
        new = self.prepare()
        self.assertNotEqual(self.ref, new)
        rows = self.service.execute_data_query(self.request, new)["data"]["rows"]
        self.assertEqual(sum(row["t.VALUE"] for row in rows), 43)
        self.assertEqual(self.prepare(), new)

    def test_commit_during_preflight_discards_plan(self):
        driver = self.service.backend.driver
        explain = driver.query_plan

        def changing(*args):
            plan = explain(*args)
            self.update()
            return plan

        with patch.object(driver, "query_plan", changing):
            result = self.service.prepare_data_query(self.request)
        self.assertEqual(result["data"], {})
        self.assertEqual(result["error"]["reason"], "source_changed")
        self.assertIs(result["error"]["scope"]["executed"], False)

    def test_commit_during_read_discards_rows(self):
        read = DBAPISession.read

        def changing(session, sql, *args, **kwargs):
            rows = read(session, sql, *args, **kwargs)
            if 'AS "t.VALUE"' in sql:
                self.update()
            return rows

        with patch.object(DBAPISession, "read", changing):
            result = self.service.execute_data_query(self.request, self.ref)
        self.assertEqual(result["data"], {})
        self.assertEqual(result["error"]["reason"], "source_changed")
        self.assertIs(result["error"]["scope"]["executed"], True)

    def test_split_source_tracks_wal_of_both_files(self):
        metadata = self.path.with_name("metadata.db")
        with closing(sqlite3.connect(metadata, isolation_level=None)) as db:
            db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE meta(ID INTEGER);")
            driver = SQLiteDriver(self.path, metadata)
            initial = driver.cache_identity()
            db.execute("INSERT INTO meta VALUES(1)")
            revised = driver.cache_identity()
            self.assertNotEqual(initial, revised)
            self.update()
            self.assertNotEqual(revised, driver.cache_identity())
